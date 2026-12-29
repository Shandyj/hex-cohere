import Foundation
import SQLite3

enum SQLValue: Equatable {
    case int(Int64), text(String)

    func number() throws -> Int64 {
        guard case .int(let n) = self else { throw Failure.database }
        return n
    }

    func string() throws -> String {
        guard case .text(let s) = self else { throw Failure.database }
        return s
    }
}

typealias SQLRow = [SQLValue]

final class Database {
    let handle: OpaquePointer

    static func check(_ code: Int32, expected: Int32 = SQLITE_OK) throws {
        if code == expected { return }
        if code & 255 == SQLITE_BUSY || code & 255 == SQLITE_LOCKED { throw Failure.busy }
        throw Failure.database
    }

    init(path: String = ":memory:", flags: Int32 = SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE) throws {
        var connection: OpaquePointer?
        let rc = sqlite3_open_v2(path, &connection, flags | SQLITE_OPEN_NOFOLLOW, nil)
        guard rc == SQLITE_OK, let db = connection else {
            sqlite3_close_v2(connection)
            throw Failure.database
        }
        handle = db
        try Self.check(sqlite3_busy_timeout(db, 350))
        _ = sqlite3_limit(db, SQLITE_LIMIT_LENGTH, 16 * 1024 * 1024)
        _ = sqlite3_limit(db, SQLITE_LIMIT_ATTACHED, 0)
        try execute("PRAGMA temp_store=MEMORY")
        try execute("PRAGMA trusted_schema=OFF")
    }

    deinit { sqlite3_close_v2(handle) }

    func query(_ sql: String, _ parameters: SQLRow = []) throws -> [SQLRow] {
        var statement: OpaquePointer?
        try Self.check(sqlite3_prepare_v2(handle, sql, -1, &statement, nil))
        guard let stmt = statement else { throw Failure.database }
        defer { sqlite3_finalize(stmt) }
        try require(sqlite3_bind_parameter_count(stmt) == parameters.count, .database)
        for (index, value) in parameters.enumerated() {
            let column = Int32(index + 1)
            switch value {
            case .int(let number):
                try Self.check(sqlite3_bind_int64(stmt, column, number))
            case .text(let text):
                try require(!text.utf8.contains(0))
                let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
                try Self.check(sqlite3_bind_text(stmt, column, text, -1, transient))
            }
        }
        var rows = [SQLRow]()
        while true {
            let step = sqlite3_step(stmt)
            if step == SQLITE_DONE { return rows }
            try Self.check(step, expected: SQLITE_ROW)
            var row = SQLRow()
            for column in 0..<sqlite3_column_count(stmt) {
                switch sqlite3_column_type(stmt, column) {
                case SQLITE_INTEGER:
                    row.append(.int(sqlite3_column_int64(stmt, column)))
                case SQLITE_TEXT:
                    guard let data = sqlite3_column_text(stmt, column) else { throw Failure.database }
                    let count = Int(sqlite3_column_bytes(stmt, column))
                    let bytes = UnsafeBufferPointer(start: data, count: count)
                    guard let string = String(bytes: bytes, encoding: .utf8), !bytes.contains(0) else {
                        throw Failure.invalid
                    }
                    row.append(.text(string))
                default:
                    throw Failure.database
                }
            }
            rows.append(row)
        }
    }

    func execute(_ sql: String, _ parameters: SQLRow = []) throws {
        _ = try query(sql, parameters)
    }

    func count(_ sql: String, _ parameters: SQLRow = []) throws -> Int64 {
        guard let value = try query(sql, parameters).first?.first else { throw Failure.database }
        return try value.number()
    }

    func transaction<T>(_ body: () throws -> T) throws -> T {
        // Deferred transactions allow unchanged batches to remain readers. A competing
        // writer during an upgrade yields BUSY_SNAPSHOT, never a stale overwrite.
        try execute("BEGIN")
        do {
            let result = try body()
            try execute("COMMIT")
            return result
        } catch {
            try? execute("ROLLBACK")
            throw error
        }
    }

    func memoryCopy() throws -> Database {
        let copy = try Database()
        // Match non-default page sizes before copying a WAL database into memory.
        let size = try count("PRAGMA page_size")
        try copy.execute("PRAGMA page_size=\(size)")
        guard let backup = sqlite3_backup_init(copy.handle, "main", handle, "main") else {
            throw Failure.database
        }
        var rc: Int32 = SQLITE_OK
        repeat {
            rc = sqlite3_backup_step(backup, 256)
        } while rc == SQLITE_OK
        let finish = sqlite3_backup_finish(backup)
        try Self.check(rc, expected: SQLITE_DONE)
        try Self.check(finish)
        return copy
    }

    func checkSchema() throws {
        try require(try count("PRAGMA user_version") == 3, .verification)
        try require(try count("""
            SELECT count(*) FROM sqlite_master WHERE type='table'
            AND name IN ('transcripts','transcripts_fts','transcript_stats','settings')
            """) == 4, .verification)
        try require(try count("""
            SELECT count(*) FROM sqlite_master WHERE type='trigger' AND tbl_name='transcripts'
            AND name IN ('transcripts_ai','transcripts_ad','transcripts_au',
                         'transcript_stats_ai','transcript_stats_ad','transcript_stats_au')
            """) == 6, .verification)
        try execute("SELECT id,\(Transcript.columns) FROM transcripts LIMIT 0")
        try execute("SELECT rowid FROM transcripts_fts WHERE transcripts_fts MATCH 'hex' LIMIT 0")
        try require(try count("SELECT count(*) FROM transcript_stats WHERE id=1") == 1, .verification)
    }

    func checkTotals() throws {
        let expected = try query("""
            SELECT count(*),coalesce(sum(word_count),0),coalesce(sum(duration_ms),0),
                   coalesce(sum(audio_bytes),0) FROM transcripts
            """)
        let actual = try query("""
            SELECT total_dictations,total_words,total_audio_ms,total_audio_bytes
            FROM transcript_stats WHERE id=1
            """)
        try require(actual == expected, .verification)
    }

    func checkIntegrity() throws {
        try require(try query("PRAGMA quick_check(1)") == [[.text("ok")]], .verification)
        try checkTotals()
    }
}

struct StoreFiles {
    static let file = "history.sqlite"
    let root: Directory
    let strict: Bool
    let main: FileStamp
    let wal: FileStamp?
    let shared: FileStamp?

    init(_ root: Directory, strict: Bool) throws {
        self.root = root
        self.strict = strict
        guard let main = try root.entry(Self.file, strict: strict) else { throw Failure.io }
        try require(main.size >= 100)
        self.main = main
        wal = try root.entry(Self.file + "-wal", strict: strict)
        shared = try root.entry(Self.file + "-shm", strict: strict)
        try require(try root.entry(Self.file + "-journal", strict: strict) == nil, .busy)
    }

    var revision: String { main.revision + "|" + (wal?.revision ?? "-") }

    func checkIdentity(stable: Bool) throws {
        try root.validate()
        let after = try StoreFiles(root, strict: strict)
        try require(after.main.identity == main.identity, .busy)
        if stable {
            try require(after.revision == revision && after.shared?.identity == shared?.identity, .busy)
        }
    }

    // A live WAL reader participates in SQLite's normal read marks. Never open
    // a detached WAL with immutable=1 or create missing upstream sidecars.
    func snapshot<T>(_ body: (Database) throws -> T) throws -> T {
        try checkIdentity(stable: true)
        let path = root.path + "/" + Self.file
        let db: Database
        if wal == nil && shared == nil {
            // A closed database with no journal is a stable image only if its
            // identity, length and timestamps remain unchanged across the read.
            let uri = URL(fileURLWithPath: path).absoluteString + "?immutable=1"
            db = try Database(path: uri, flags: SQLITE_OPEN_READONLY | SQLITE_OPEN_URI)
        } else {
            try require(wal != nil && shared != nil, .busy)
            db = try Database(path: path, flags: SQLITE_OPEN_READONLY)
        }
        try db.execute("PRAGMA query_only=ON")
        let value = try db.transaction { try body(db) }
        try checkIdentity(stable: wal == nil)
        return value
    }

    func writer() throws -> Database {
        try require(strict, .unsafe)
        try checkIdentity(stable: false)
        let db = try Database(path: root.path + "/" + Self.file, flags: SQLITE_OPEN_READWRITE)
        try require(sqlite3_db_readonly(db.handle, "main") == 0, .database)
        try require(try db.query("PRAGMA journal_mode") == [[.text("wal")]], .verification)
        try db.execute("PRAGMA synchronous=FULL")
        try checkIdentity(stable: false)
        return db
    }
}
