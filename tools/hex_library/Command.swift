import Darwin
import Foundation

final class Counts: Encodable {
    var sources = 0
    var skippedSources = 0
    var scanned = 0
    var inserted = 0
    var matched = 0
    var updated = 0
    var unchanged = 0
    var conflicts = 0
    var tombstoned = 0
    var expired = 0
    var ignored = 0
    var disappeared = 0
    var declaredAudio = 0
    var copiedAudio = 0
    var copiedBytes: Int64 = 0
    var verifiedAudio = 0
    var missingAudio = 0
    var unsafeAudio = 0
    var cappedAudio = 0
    var removed = 0
    var removedAudio = 0
    var busy = 0
    var errors = 0
}

struct Options {
    enum Mode: String { case dry = "--dry-run", sync = "--sync", rollback = "--rollback" }
    let mode: Mode
    let profile: Directory
    let sources: [Source]
    let audio: Bool
    let audit: Bool

    init(_ arguments: [String]) throws {
        var args = arguments.makeIterator()
        var requested: Mode?
        var path: String?
        var specs = [SourceSpec]()
        var flags = Set<String>()
        while let arg = args.next() {
            if arg == "--rust" || arg == "--blood" {
                guard let name = args.next(), let root = args.next() else { throw Failure.usage }
                specs.append(SourceSpec(kind: arg == "--rust" ? .rust : .blood, name: name, root: root))
                continue
            }
            try require(flags.insert(arg).inserted, .usage)
            if let operation = Mode(rawValue: arg) {
                try require(requested == nil, .usage)
                requested = operation
            } else if arg == "--profile" {
                path = args.next()
            } else {
                try require(["--audio", "--saved-sources", "--audit"].contains(arg), .usage)
            }
        }
        guard let path, let requested else { throw Failure.usage }
        try require(path.hasSuffix("/Library/Application Support/Hex Metal"), .unsafe)
        let destination = try Directory(path, strict: true)
        let enabled = flags.contains("--audio")
        if flags.contains("--saved-sources") {
            let list = try destination.read("library-sources.json", limit: 256 * 1024, strict: true)
            specs += try JSONDecoder().decode([SourceSpec].self, from: list)
        }
        try require(specs.count <= 128, .usage)
        if requested == .rollback {
            try require(specs.isEmpty && !flags.contains("--saved-sources") &&
                        !flags.contains("--audit"), .usage)
        } else {
            try require(!specs.isEmpty, .usage)
        }
        var names = Set<String>()
        var directories = [destination]
        var validated = [Source]()
        for spec in specs {
            try require(names.insert(spec.name).inserted, .usage)
            let source = try Source(spec, audioEnabled: enabled)
            for directory in directories {
                try require(!directory.lineage.contains(source.root.identity) &&
                            !source.root.lineage.contains(directory.identity), .unsafe)
            }
            validated.append(source)
            directories.append(source.root)
        }
        mode = requested
        profile = destination
        sources = validated
        audio = enabled
        audit = flags.contains("--audit") || mode == .dry
    }
}

func nowMS() -> Int64 { Int64(Date().timeIntervalSince1970 * 1000) }

struct Retention: Equatable {
    let slug: String
    let age: Int64?

    init(_ db: Database) throws {
        let rows = try db.query("SELECT value FROM settings WHERE key='history_retention'")
        slug = try rows.first?.first?.string() ?? "forever"
        switch slug {
        case "off", "none": age = 0
        case "24h", "1d": age = 86_400_000
        case "7d": age = 7 * 86_400_000
        case "30d": age = 30 * 86_400_000
        case "forever": age = nil
        default: throw Failure.invalid
        }
    }

    func allows(_ created: Int64) -> Bool {
        guard let age else { return true }
        return age > 0 && created >= nowMS() - age
    }
}

final class Library {
    let options: Options
    let counts: Counts
    let db: Database
    let retention: Retention
    let started = nowMS()
    var initial = false
    var recordings: Directory?
    var audioQueue = [(Int64, Incoming)]()
    var simulatedAudio = Set<Int64>()
    var dry: Bool { options.mode == .dry }

    init(_ options: Options, _ counts: Counts, db: Database) throws {
        self.options = options
        self.counts = counts
        self.db = db
        retention = try Retention(db)
        recordings = try options.profile.child("recordings", strict: true)
    }

    static func run(_ arguments: [String], counts: Counts) throws {
        let options = try Options(arguments)
        counts.sources = options.sources.count
        let files = try StoreFiles(options.profile, strict: true)
        // Validate the app schema before opening any destination for writing.
        var idle = false
        let copy = try files.snapshot { db -> Database? in
            try db.checkSchema()
            if options.mode == .dry { return try db.memoryCopy() }
            if options.mode == .sync && !options.audit {
                let inspection = try Library(options, counts, db: db)
                if try inspection.installed(), try inspection.changedSources().isEmpty,
                   try db.count("SELECT count(*) FROM hex_library_pending") == 0 {
                    idle = true
                }
            }
            return nil
        }
        if idle {
            counts.skippedSources = counts.sources
            return
        }
        let lock = try options.mode == .dry ? nil : options.profile.lock()
        defer { withExtendedLifetime(lock) {} }
        let db = try copy ?? files.writer()
        try db.checkSchema()
        let library = try Library(options, counts, db: db)
        try library.process()
        try files.checkIdentity(stable: false)
    }

    func gate(_ source: Source) throws -> String {
        let targetStamp = try recordings?.handle.stamp(directory: true, strict: true).revision ?? "-"
        return digest("\(source.revision)|\(retention.slug)|\(targetStamp)")
    }

    func installed() throws -> Bool {
        let exists = try db.count("""
            SELECT count(*) FROM sqlite_master WHERE type='table' AND name='hex_library_control'
            """) == 1
        if exists {
            try require(try db.count("SELECT version FROM hex_library_control WHERE id=1") == 1)
        }
        return exists
    }

    func changedSources() throws -> [Source] {
        var changed = [Source]()
        for source in options.sources {
            let known = try db.query("""
                SELECT kind,revision FROM hex_library_sources WHERE name=?
                """, [.text(source.spec.name)]).first
            if let known {
                try require(try known[0].string() == source.spec.kind.rawValue, .unsafe)
                if !options.audit, try known[1].string() == gate(source) { continue }
            }
            changed.append(source)
        }
        return changed
    }

    func process() throws {
        let exists = try installed()
        if options.mode == .rollback {
            guard exists else { return }
            try db.checkIntegrity()
            try recoverFiles()
            try rollback()
            try finish("rollback")
            return
        }
        if retention.age == 0 {
            counts.skippedSources = counts.sources
            return
        }
        let changed = exists ? try changedSources() : options.sources
        counts.skippedSources = counts.sources - changed.count
        if changed.isEmpty && exists {
            if try db.count("SELECT count(*) FROM hex_library_pending") == 0 { return }
        }
        if !exists || options.audit { try db.checkIntegrity() }
        // Validate every changed store before mutating the first one.
        var entries = [Incoming]()
        for source in changed { entries += try source.read() }
        entries.sort {
            if $0.value.created != $1.value.created { return $0.value.created < $1.value.created }
            return $0.key < $1.key
        }
        if !exists { try installSchema() }
        initial = try db.count("SELECT initial_done FROM hex_library_control WHERE id=1") == 0
        try recoverFiles()
        try merge(entries)
        try markMissing(changed, entries: entries)
        for (target, incoming) in audioQueue.reversed() {
            try importAudio(target, incoming)
        }
        try finish("sync", sources: changed)
    }

    func finish(_ operation: String, sources: [Source] = []) throws {
        try db.transaction {
            try db.checkTotals()
            try require(try Retention(db) == retention, .busy)
            let end = nowMS()
            if operation == "sync" {
                for source in sources {
                    // Directory stamps change on publication of late audio.
                    // A damaged file must not cause a full scan every minute.
                    let stamp = try gate(source)
                    try db.execute("""
                        INSERT INTO hex_library_sources(name,kind,revision,checked_ms) VALUES(?,?,?,?)
                        ON CONFLICT(name) DO UPDATE SET revision=excluded.revision,checked_ms=excluded.checked_ms
                        """, [.text(source.spec.name), .text(source.spec.kind.rawValue), .text(stamp), .int(end)])
                }
                try db.execute("UPDATE hex_library_control SET initial_done=1 WHERE id=1")
            }
            try db.execute("""
                INSERT INTO hex_library_runs(started_ms,finished_ms,operation,counts) VALUES(?,?,?,?)
                """, [.int(started), .int(end), .text(operation), .text(try json(counts))])
            try db.execute("""
                DELETE FROM hex_library_runs WHERE id <= (SELECT max(id)-256 FROM hex_library_runs)
                """)
        }
    }
}

#if !HEX_LIBRARY_TESTS
@main
struct HexLibrary {
    static func main() {
        _ = umask(0o077)
        let counts = Counts()
        var status: Int32 = 0
        do {
            try Library.run(Array(CommandLine.arguments.dropFirst()), counts: counts)
        } catch {
            counts.errors += 1
            switch error {
            case Failure.usage: status = 64
            case Failure.busy:
                counts.busy += 1
                status = 75
            default: status = 1
            }
        }
        print((try? json(counts)) ?? "{\"errors\":1}")
        exit(status)
    }
}
#endif
