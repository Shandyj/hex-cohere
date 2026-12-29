#if HEX_LIBRARY_TESTS
import Darwin
import Foundation

// Compile instead of the production entry point. Never accepts a user path.
@main
struct SyntheticTests {
    struct Failed: Error {
        let line: UInt
    }

    static func expect(_ condition: @autoclosure () throws -> Bool, line: UInt = #line) throws {
        if try !condition() { throw Failed(line: line) }
    }

    static func refuse(_ body: () throws -> Void, line: UInt = #line) throws {
        do { try body() }
        catch { return }
        throw Failed(line: line)
    }

    static func make(_ path: String) throws -> String {
        try FileManager.default.createDirectory(atPath: path, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        return path
    }

    static func save(_ data: Data, _ path: String) throws {
        try data.write(to: URL(fileURLWithPath: path), options: .atomic)
        try expect(chmod(path, 0o600) == 0)
    }

    static func wav(_ sample: UInt8) -> Data {
        Data([82,73,70,70, 40,0,0,0, 87,65,86,69, 102,109,116,32, 16,0,0,0, 1,0,1,0,
              128,62,0,0, 0,125,0,0, 2,0,16,0, 100,97,116,97, 4,0,0,0, sample,0,0,0])
    }

    static func initialise(_ profile: String) throws -> Database {
        let db = try Database(path: profile + "/history.sqlite")
        try db.execute("PRAGMA journal_mode=WAL")
        try db.execute("PRAGMA wal_autocheckpoint=0")
        try db.execute("""
            CREATE TABLE transcripts(
                id INTEGER PRIMARY KEY AUTOINCREMENT, created_ms INTEGER NOT NULL,
                raw_text TEXT NOT NULL, final_text TEXT NOT NULL, app_bundle TEXT NOT NULL DEFAULT '',
                model_name TEXT NOT NULL DEFAULT '', duration_ms INTEGER NOT NULL DEFAULT 0,
                asr_ms INTEGER NOT NULL DEFAULT 0, word_count INTEGER NOT NULL DEFAULT 0,
                audio_path TEXT NOT NULL DEFAULT '', audio_bytes INTEGER NOT NULL DEFAULT 0,
                prev_final_text TEXT NOT NULL DEFAULT '', cleanup_ms INTEGER NOT NULL DEFAULT 0,
                prev_raw_text TEXT NOT NULL DEFAULT '', prev_model_name TEXT NOT NULL DEFAULT '',
                prev_asr_ms INTEGER NOT NULL DEFAULT -1)
            """)
        try db.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        try db.execute("CREATE INDEX idx_transcripts_created_ms ON transcripts(created_ms DESC,id DESC)")
        try db.execute("""
            CREATE VIRTUAL TABLE transcripts_fts USING fts5(
                final_text,app_bundle,content='transcripts',content_rowid='id')
            """)
        try db.execute("""
            CREATE TABLE transcript_stats(id INTEGER PRIMARY KEY,total_dictations INTEGER,total_words INTEGER,
                                          total_audio_ms INTEGER,total_audio_bytes INTEGER)
            """)
        try db.execute("INSERT INTO transcript_stats VALUES(1,0,0,0,0)")
        let insert = """
            INSERT INTO transcripts_fts(rowid,final_text,app_bundle) VALUES(new.id,new.final_text,new.app_bundle);
            """
        let delete = """
            INSERT INTO transcripts_fts(transcripts_fts,rowid,final_text,app_bundle)
            VALUES('delete',old.id,old.final_text,old.app_bundle);
            """
        for (suffix, event, body, delta) in [
            ("ai", "INSERT", insert, "1"),
            ("ad", "DELETE", delete, "-1"),
            ("au", "UPDATE", delete + insert, "0")
        ] {
            try db.execute("CREATE TRIGGER transcripts_\(suffix) AFTER \(event) ON transcripts BEGIN \(body) END")
            func change(_ field: String) -> String {
                (suffix == "ad" ? "" : "+new.\(field)") + (suffix == "ai" ? "" : "-old.\(field)")
            }
            try db.execute("""
                CREATE TRIGGER transcript_stats_\(suffix) AFTER \(event) ON transcripts BEGIN
                    UPDATE transcript_stats SET total_dictations=total_dictations+(\(delta)),
                    total_words=total_words\(change("word_count")),
                    total_audio_ms=total_audio_ms\(change("duration_ms")),
                    total_audio_bytes=total_audio_bytes\(change("audio_bytes")) WHERE id=1;
                END
                """)
        }
        try db.execute("PRAGMA user_version=3")
        return db
    }

    static func entry(_ id: Int, _ when: Int64, _ text: String, audio: Bool = false) -> [String: Any] {
        ["id": id, "timestamp_ms": when, "kind": "dictation", "raw_text": text, "final_text": text,
         "audio_ms": 200, "inference_ms": 31, "recording_bytes": audio ? 48 : 0,
         "application": "org.example.synthetic", "model": "synthetic", "language": "en",
         "processing": ["profile": "test", "latency_ms": 11] as [String: Any]]
    }

    static func rust(_ path: String, _ entries: [[String: Any]]) throws {
        let object: [String: Any] = ["version": 1, "next_id": 200, "entries": entries]
        try save(JSONSerialization.data(withJSONObject: object), path + "/history.json")
    }

    @discardableResult
    static func run(_ args: [String], line: UInt = #line) throws -> Counts {
        let counts = Counts()
        do { try Library.run(args, counts: counts) }
        catch { throw Failed(line: line) }
        return counts
    }

    static func exercise(_ root: String) throws {
        let profile = try make(root + "/Library/Application Support/Hex Metal")
        let source = try make(root + "/source")
        let alternate = try make(root + "/alternate")
        let audio = try make(source + "/history-audio")
        let blood = try make(root + "/old")
        let original = try make(blood + "/recordings")
        let db = try initialise(profile)
        // Keep the writer open. Both schema and content are in the WAL.
        let old = try initialise(blood)
        defer { withExtendedLifetime(old) {} }
        let now = nowMS()
        let prior = now - 40 * 86_400_000
        let oldAudio = original + "/rec-1.wav"
        try save(wav(7), oldAudio)
        try old.execute("""
            INSERT INTO transcripts(created_ms,raw_text,final_text,word_count,audio_path,audio_bytes,
                                    prev_final_text,prev_raw_text,prev_model_name,prev_asr_ms)
            VALUES(?,'synthetic','continental',1,?,48,'earlier','prior','old',3)
            """, [.int(now - 50), .text(oldAudio)])
        let oldFiles = try StoreFiles(Directory(blood), strict: false)
        try expect(oldFiles.wal != nil)
        let first = entry(1, now - 25, "lantern arch", audio: true)
        let second = entry(2, now, "initial")
        var cancelled = entry(3, now, "cancelled")
        cancelled["cancelled"] = true
        try save(wav(3), audio + "/1.wav")
        try rust(source, [first, second, cancelled])
        try rust(alternate, [first])
        let config = profile + "/library-sources.json"
        let saved = [SourceSpec(kind: .rust, name: "alpha", root: source),
                     SourceSpec(kind: .blood, name: "beta", root: blood)]
        try save(Data(json(saved).utf8), config)
        let base = ["--profile", profile]
        let args = base + ["--saved-sources"]
        let enabled = args + ["--sync", "--audio"]
        let dry = try run(args + ["--dry-run", "--audio"])
        try expect(dry.inserted == 3 && dry.copiedAudio == 2 && dry.ignored == 1)
        try expect(db.count("SELECT count(*) FROM transcripts") == 0)
        try expect(db.count("SELECT count(*) FROM sqlite_master WHERE name LIKE 'hex_library_%'") == 0)
        try expect(!FileManager.default.fileExists(atPath: profile + "/recordings"))
        let text = try run(args + ["--sync"])
        try expect(text.inserted == 3 && text.copiedAudio == 0)
        try expect(db.count("SELECT total_words FROM transcript_stats") == 4)
        try expect(db.count("SELECT count(*) FROM transcripts_fts WHERE transcripts_fts MATCH 'lantern'") == 1)
        try expect(db.count("SELECT prev_asr_ms FROM transcripts WHERE id=1") == 3)
        try expect(db.count("SELECT cleanup_ms FROM transcripts WHERE id=2") == 11)
        let linked = try run(enabled)
        try expect(linked.copiedAudio == 2 && linked.verifiedAudio == 2 && linked.inserted == 0)
        let imported = profile + "/recordings/rec-2.wav"
        try expect(Data(contentsOf: URL(fileURLWithPath: imported)) == wav(3))
        try expect(db.count("SELECT total_audio_bytes FROM transcript_stats") == 96)
        try expect(run(enabled).skippedSources == 2)
        try expect(run(enabled + ["--audit"]).verifiedAudio == 2)
        try expect(run(args + ["--sync"]).copiedAudio == 0)
        try expect(Data(contentsOf: URL(fileURLWithPath: imported)) == wav(3))
        let duplicate = enabled + ["--rust", "gamma", alternate]
        try expect(run(duplicate).matched == 1)
        try rust(source, [first, entry(2, now, "revised")])
        try expect(run(enabled).updated == 1)
        try expect(db.count("SELECT count(*) FROM transcripts_fts WHERE transcripts_fts MATCH 'initial'") == 0)
        try db.execute("UPDATE transcripts SET final_text='local' WHERE id=3")
        try rust(source, [first, entry(2, now, "external")])
        try expect(run(enabled).conflicts == 1)
        try expect(db.count("SELECT count(*) FROM transcripts WHERE final_text='local'") == 1)
        try db.execute("DELETE FROM transcripts WHERE id=2")
        try FileManager.default.removeItem(atPath: imported)
        try expect(run(duplicate + ["--audit"]).tombstoned == 2)
        try expect(db.count("SELECT count(*) FROM hex_library_origins WHERE target=2 AND metadata!=''") == 0)
        try db.execute("UPDATE transcripts SET audio_path='',audio_bytes=0 WHERE id=1")
        try FileManager.default.removeItem(atPath: profile + "/recordings/rec-1.wav")
        try expect(run(enabled + ["--audit"]).copiedAudio == 0)
        try db.execute("INSERT INTO settings VALUES('history_retention','7d')")
        try rust(source, [entry(10, prior, "expired")])
        let pruned = try run(enabled)
        try expect(pruned.expired == 1 && pruned.disappeared > 0)
        try db.execute("UPDATE settings SET value='forever'")
        try expect(run(enabled).inserted == 0)
        try rust(source, [entry(2, now, "external")])
        try expect(run(enabled).tombstoned == 1)
        try db.checkIntegrity()
        try expect(StoreFiles(Directory(blood), strict: false).revision == oldFiles.revision)
        try expect(Data(contentsOf: URL(fileURLWithPath: oldAudio)) == wav(7))
        try refuse { try run(enabled + ["--rust", "alpha", alternate]) }
        try refuse { try run(enabled + ["--rust", "other", source]) }
        try refuse { try run(base + ["--blood", "self", profile, "--sync"]) }
        try expect(chmod(config, 0o644) == 0)
        try refuse { try run(enabled) }
        try expect(chmod(config, 0o600) == 0)
        let alias = root + "/linked"
        try expect(symlink(source, alias) == 0)
        try refuse { try run(base + ["--rust", "alias", alias, "--sync"]) }
        try expect(link(config, root + "/hard") == 0)
        try refuse { try run(enabled) }
        try expect(unlink(root + "/hard") == 0)
        try save(Data("{".utf8), source + "/history.json")
        try refuse { try run(enabled) }
        try rust(source, [entry(12, now, "badlink", audio: true)])
        try expect(symlink(oldAudio, audio + "/12.wav") == 0)
        try expect(run(enabled).unsafeAudio == 1)
        try save(wav(1), audio + "/13.wav")
        try rust(source, [entry(13, now, "unstable", audio: true)])
        let lock = try Directory(profile).lock()
        try withExtendedLifetime(lock) {
            try refuse { try run(enabled) }
        }
    }

    static func undo(_ root: String) throws {
        let profile = try make(root + "/Library/Application Support/Hex Metal")
        let rustRoot = try make(root + "/fixture")
        let audio = try make(rustRoot + "/history-audio")
        let time = nowMS()
        let native = entry(1, time - 5, "native", audio: true)
        try rust(rustRoot, [native, entry(2, time, "imported", audio: true), entry(3, time + 1, "edited")])
        try save(wav(11), audio + "/1.wav")
        try save(wav(12), audio + "/2.wav")
        do {
            let db = try initialise(profile)
            try db.execute("""
                INSERT INTO transcripts(created_ms,raw_text,final_text,word_count) VALUES(?,'native','native',1)
                """, [.int(time - 5)])
        }
        let base = ["--profile", profile]
        let imported = try run(base + ["--rust", "synthetic", rustRoot, "--sync", "--audio"])
        try expect(imported.inserted == 2 && imported.matched == 1 && imported.copiedAudio == 2)
        let db = try StoreFiles(Directory(profile), strict: true).writer()
        try db.execute("UPDATE transcripts SET final_text='mine' WHERE id=3")
        let undone = try run(base + ["--rollback"])
        try expect(undone.removed == 1 && undone.removedAudio == 2 && undone.conflicts == 1)
        try expect(db.count("SELECT count(*) FROM transcripts WHERE final_text IN ('native','mine')") == 2)
        try expect(db.count("SELECT total_audio_bytes FROM transcript_stats") == 0)
        try expect(run(base + ["--rollback"]).removed == 0)
        try expect(Data(contentsOf: URL(fileURLWithPath: audio + "/2.wav")) == wav(12))
        try db.checkIntegrity()
    }

    static func main() {
        _ = umask(0o077)
        do {
            let manager = FileManager.default
            // Foundation shortens /private/var to /var, a symlink refused by SQLite.
            let temporary = ProcessInfo.processInfo.environment["TMPDIR"] ?? manager.temporaryDirectory.path
            guard let physical = realpath(temporary, nil) else { throw Failed(line: #line) }
            defer { free(physical) }
            let parent = URL(fileURLWithPath: String(cString: physical), isDirectory: true)
            let directory = parent.appendingPathComponent(UUID().uuidString)
            try manager.createDirectory(at: directory, withIntermediateDirectories: false,
                                        attributes: [.posixPermissions: 0o700])
            defer { try? manager.removeItem(at: directory) }
            try exercise(directory.path + "/merge")
            try undo(directory.path + "/undo")
            print("{\"errors\":0,\"suites\":2}")
        } catch {
            let line = (error as? Failed)?.line ?? 0
            print("{\"errors\":1,\"line\":\(line)}")
            exit(1)
        }
    }
}
#endif
