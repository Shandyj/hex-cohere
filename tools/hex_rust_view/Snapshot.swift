import Foundation
import SQLite3

// Never pass the original path to SQLite, even for SQLITE_OPEN_READONLY.
// A WAL reader can create sidecars and write read marks. Only the disposable
// copies of main and WAL are opened. SQLite reconstructs its own private SHM.
struct SourceStore: Equatable {
    static let main = "history.sqlite"
    static let wal = main + "-wal"
    static let shm = main + "-shm"
    static let journal = main + "-journal"
    static let files = [main, wal, shm, journal]

    let database: Stamp
    let log: Stamp?
    let shared: Stamp?
    let frontier: Data?
    let recordings: Stamp?

    init(_ root: Directory) throws {
        try root.validate()
        try check(try root.entry(Self.journal) == nil, .changed)
        guard let main = try root.entry(Self.main) else { throw ViewError.invalid }
        try check(main.size >= 100 && main.size <= 2_147_483_648, .limit)
        database = main
        let wal = try root.entry(Self.wal)
        let shm = try root.entry(Self.shm)
        try check((wal == nil) == (shm == nil), .changed)
        log = wal
        shared = shm
        if let wal, let shm {
            try check(wal.size <= 2_147_483_648, .limit)
            let state = try Self.index(root, stamp: shm)
            if wal.size == 0 {
                // macOS can truncate the WAL at last close but leave the last
                // frame index in SHM. No frames are readable. Require a stable
                // main file with the checkpointed page count in that case.
                if state[0..<4].contains(where: { $0 != 0 }) {
                    let pages = state[4..<8].withUnsafeBytes { $0.loadUnaligned(as: UInt32.self) }
                    let header = try root.open(Self.main, expected: main).read(100)
                    let count = header[28..<32].withUnsafeBytes { UInt32(bigEndian: $0.loadUnaligned(as: UInt32.self)) }
                    let size = Int64(header[16]) * 256 + Int64(header[17])
                    try check(pages > 0 && pages == count && header[24..<28] == header[92..<96]
                              && main.size == Int64(count) * (size == 1 ? 65536 : size), .changed)
                }
                frontier = nil
            } else {
                try check(wal.size >= 32 && state[0..<4].contains { $0 != 0 }, .changed)
                frontier = state
            }
        } else {
            frontier = nil
        }
        recordings = try root.entry("recordings", directory: true)
        _ = try root.child("recordings")
    }

    // SQLite and bsqlite publish duplicate WalIndexHdr structures. Compare
    // mxFrame, page count, frame checksum and salts with SQLite's recovery.
    // Otherwise an ignored or incomplete WAL could resurrect deleted rows.
    private static func index(_ dir: Directory, stamp: Stamp) throws -> Data {
        try check(stamp.size >= 32768 && stamp.size % 32768 == 0, .changed)
        let file = try dir.open(shm, expected: stamp)
        let data = try file.read(96)
        try check(data[0..<48] == data[48..<96] && data[12] == 1, .changed)
        return data.subdata(in: 16..<40)
    }

    func verify(_ root: Directory) throws {
        try check(try SourceStore(root) == self, .changed)
    }

    func read<T>(_ root: Directory, in scratch: Directory, _ body: (Database) throws -> T) throws -> T {
        let input = try root.open(Self.main, expected: database)
        try scratch.replicate(Self.main, from: input, stamp: database)
        if let log {
            let file = try root.open(Self.wal, expected: log)
            try scratch.replicate(Self.wal, from: file, stamp: log)
        } else {
            // A clean shutdown can leave a WAL-mode database without sidecars.
            // Apple's read-only SQLite cannot create the missing WAL. Provide
            // an empty log in the disposable copy only, after confirming absence.
            try scratch.save(Self.wal, Data())
        }
        try verify(root)
        try scratch.validate()
        let db = try Database(scratch.path + "/" + Self.main)
        defer { db.close() }
        try db.validate()
        if let frontier {
            guard let copy = try scratch.entry(Self.shm) else { throw ViewError.changed }
            try check(try Self.index(scratch, stamp: copy) == frontier, .changed)
        }
        return try body(db)
    }
}

struct Row {
    let stmt: OpaquePointer

    func int(_ column: Int32) throws -> Int64 {
        try check(sqlite3_column_type(stmt, column) == SQLITE_INTEGER, .invalid)
        return sqlite3_column_int64(stmt, column)
    }

    func text(_ column: Int32) throws -> String {
        guard sqlite3_column_type(stmt, column) == SQLITE_TEXT,
              let start = sqlite3_column_text(stmt, column) else { throw ViewError.invalid }
        let bytes = UnsafeBufferPointer(start: start, count: Int(sqlite3_column_bytes(stmt, column)))
        guard !bytes.contains(0), let value = String(bytes: bytes, encoding: .utf8) else {
            throw ViewError.invalid
        }
        return value
    }
}

final class Database {
    private var handle: OpaquePointer?

    init(_ path: String) throws {
        var connection: OpaquePointer?
        let flags = SQLITE_OPEN_READONLY | SQLITE_OPEN_NOFOLLOW | SQLITE_OPEN_PRIVATECACHE
        guard sqlite3_open_v2(path, &connection, flags, nil) == SQLITE_OK, let db = connection else {
            sqlite3_close_v2(connection)
            throw ViewError.database
        }
        handle = db
        try check(sqlite3_db_readonly(db, "main") == 1, .database)
        _ = sqlite3_limit(db, SQLITE_LIMIT_ATTACHED, 0)
        _ = sqlite3_limit(db, SQLITE_LIMIT_LENGTH, 16 * 1024 * 1024)
        try rows("PRAGMA trusted_schema=OFF") { _ in }
        try rows("PRAGMA temp_store=MEMORY") { _ in }
        try rows("PRAGMA query_only=ON") { _ in }
        try rows("BEGIN") { _ in }
    }

    func close() {
        if let handle { sqlite3_close_v2(handle) }
        handle = nil
    }

    deinit { close() }

    func rows(_ sql: String, _ body: (Row) throws -> Void) throws {
        var statement: OpaquePointer?
        guard let handle, sqlite3_prepare_v2(handle, sql, -1, &statement, nil) == SQLITE_OK,
              let stmt = statement else { throw ViewError.database }
        defer { sqlite3_finalize(stmt) }
        while true {
            switch sqlite3_step(stmt) {
            case SQLITE_DONE: return
            case SQLITE_ROW: try body(Row(stmt: stmt))
            default: throw ViewError.database
            }
        }
    }

    func string(_ sql: String) throws -> String? {
        var value: String?
        try rows(sql) { row in
            try check(value == nil, .database)
            value = try row.text(0)
        }
        return value
    }

    func validate() throws {
        var version: Int64?
        try rows("PRAGMA user_version") { version = try $0.int(0) }
        try check(version == 3)
        var tables = Set<String>()
        try rows("""
            SELECT name FROM sqlite_master WHERE type='table' AND rootpage>0
            AND name IN ('transcripts','settings')
            """) { tables.insert(try $0.text(0)) }
        try check(tables == ["settings", "transcripts"])
        for table in tables {
            try rows("PRAGMA table_xinfo(\(table))") { row in
                try check(try row.int(6) == 0)
                if table == "transcripts", try row.text(1) == "id" {
                    try check(try row.int(5) == 1 && row.text(2).uppercased() == "INTEGER")
                }
            }
        }
        try check(try string("PRAGMA quick_check(1)") == "ok", .database)
    }
}
