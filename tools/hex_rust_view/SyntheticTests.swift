#if HEX_RUST_VIEW_TESTS
import Darwin
import Foundation
import SQLite3

private struct Failure: Error {
    let line: UInt
}

private func expect(_ value: @autoclosure () throws -> Bool, line: UInt = #line) throws {
    if try !value() { throw Failure(line: line) }
}

private func refuse(_ body: () throws -> Void, line: UInt = #line) throws {
    do { try body() }
    catch { return }
    throw Failure(line: line)
}

// Independent decoder for the part of Rust's v1 contract this view emits.
private struct FixtureHistory: Decodable {
    struct Processing: Decodable {
        let profile: String
        let latency_ms: UInt64
    }
    struct Entry: Decodable {
        let id: UInt64
        let timestamp_ms: UInt64
        let kind: String
        let raw_text: String
        let final_text: String
        let application: String?
        let model: String?
        let cancelled: Bool?
        let audio_ms: UInt64
        let inference_ms: UInt64
        let total_ms: UInt64?
        let recording_bytes: UInt64?
        let processing: Processing?
    }
    let version: UInt32
    let next_id: UInt64
    let entries: [Entry]
}

private struct FixtureSettings: Decodable {
    struct Labs: Decodable { let keep_recordings: Bool }
    let labs: Labs
    let history_retention: String
}

private final class Fixture {
    let root: Directory
    let profile: Directory
    let audio: Directory
    let dbPath: String
    let now = RustView.now()
    private var writer: OpaquePointer?

    init(_ root: Directory) throws {
        self.root = root
        let library = try root.create("Library")
        profile = try library.create("Application Support").create("Hex Metal")
        audio = try profile.create("recordings")
        dbPath = profile.path + "/history.sqlite"
        let flags = SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_NOFOLLOW
        try expect(sqlite3_open_v2(dbPath, &writer, flags, nil) == SQLITE_OK)
        try sql("PRAGMA journal_mode=WAL")
        try sql("PRAGMA wal_autocheckpoint=0")
        try sql("PRAGMA user_version=3")
        try sql("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        try sql("""
            CREATE TABLE transcripts(
                id INTEGER PRIMARY KEY AUTOINCREMENT, created_ms INTEGER NOT NULL,
                raw_text TEXT NOT NULL, final_text TEXT NOT NULL,
                app_bundle TEXT NOT NULL DEFAULT '', model_name TEXT NOT NULL DEFAULT '',
                duration_ms INTEGER NOT NULL DEFAULT 0, asr_ms INTEGER NOT NULL DEFAULT 0,
                word_count INTEGER NOT NULL DEFAULT 0, audio_path TEXT NOT NULL DEFAULT '',
                audio_bytes INTEGER NOT NULL DEFAULT 0, prev_final_text TEXT NOT NULL DEFAULT '',
                cleanup_ms INTEGER NOT NULL DEFAULT 0, prev_raw_text TEXT NOT NULL DEFAULT '',
                prev_model_name TEXT NOT NULL DEFAULT '', prev_asr_ms INTEGER NOT NULL DEFAULT -1)
            """)
    }

    func close() {
        if let writer { sqlite3_close_v2(writer) }
        writer = nil
    }

    // macOS may keep an empty WAL pair after close. Force the sidecar-free
    // case only on this private synthetic database, after a verified checkpoint.
    func closeCheckpointedFixture() throws {
        try sql("PRAGMA wal_checkpoint(TRUNCATE)")
        close()
        if let log = try profile.entry(SourceStore.wal) {
            try expect(log.size == 0)
            try expect(unlinkat(profile.fd, SourceStore.wal, 0) == 0)
        }
        if try profile.entry(SourceStore.shm) != nil {
            try expect(unlinkat(profile.fd, SourceStore.shm, 0) == 0)
        }
    }

    deinit { close() }

    func sql(_ statement: String, line: UInt = #line) throws {
        guard let writer, sqlite3_exec(writer, statement, nil, nil, nil) == SQLITE_OK else {
            throw Failure(line: line)
        }
    }

    static func wav(_ rate: Int) -> Data {
        var bytes = Data([82,73,70,70, 40,0,0,0, 87,65,86,69, 102,109,116,32, 16,0,0,0,
                          1,0,1,0, 128,62,0,0, 0,125,0,0, 2,0,16,0, 100,97,116,97, 4,0,0,0,
                          0,0,0,0])
        if rate == 48_000 { bytes.replaceSubrange(24..<32, with: [128,187,0,0,0,119,1,0]) }
        return bytes
    }

    func insert(_ id: Int, time: Int64, raw: String, final: String, rate: Int? = nil) throws {
        let leaf = "rec-\(id).wav"
        let path = rate == nil ? "" : audio.path + "/" + leaf
        if let rate, rate > 0 { try audio.save(leaf, Self.wav(rate)) }
        func quoted(_ value: String) -> String { "'" + value.replacingOccurrences(of: "'", with: "''") + "'" }
        try sql("""
            INSERT INTO transcripts(id,created_ms,raw_text,final_text,app_bundle,model_name,
                duration_ms,asr_ms,cleanup_ms,audio_path,audio_bytes)
            VALUES(\(id),\(time),\(quoted(raw)),\(quoted(final)),'org.example','sample',
                1950,23,7,\(quoted(path)),\(rate == nil ? 0 : 48))
            """)
    }

    func scratch() throws -> Directory { try root.create(UUID().uuidString) }

    func args(_ dir: Directory) -> [String] {
        ["--output", dir.path + "/view", "--profile", profile.path]
    }

    func project(line: UInt = #line) throws -> (Directory, Counts) {
        let parent = try scratch()
        let (code, json) = RustView.response(args(parent))
        try expect(code == 0 && !json.contains("/") && !json.contains("sample"), line: line)
        let counts = try JSONDecoder().decode(Counts.self, from: Data(json.utf8))
        guard let view = try parent.child("view") else { throw Failure(line: line) }
        try expect(counts.errors == 0 && parent.names() == ["view"], line: line)
        return (view, counts)
    }

    func rejected(line: UInt = #line) throws {
        let parent = try scratch()
        let (code, json) = RustView.response(args(parent))
        try expect(code != 0 && !json.contains("/") && !json.contains("sample"), line: line)
        try expect(json.contains(#""errors":1"#) && parent.names().isEmpty, line: line)
    }

    func read(_ directory: Directory, _ name: String) throws -> Data {
        guard let stamp = try directory.entry(name) else { throw Failure(line: #line) }
        return try directory.open(name, expected: stamp).read(Int(stamp.size))
    }

    func snapshot() throws {
        let old = now - 60 * 86_400_000
        let raw = "sample \"one\"\n"
        for (id, rate) in [(1, nil), (2, 16_000), (3, 16_000), (4, 48_000)] as [(Int, Int?)] {
            try insert(id, time: old, raw: raw, final: "Example.", rate: rate)
        }
        try insert(5, time: now, raw: raw, final: "Example.")
        try insert(6, time: now, raw: "withheld", final: " \t\n", rate: 16_000)
        try insert(7, time: now, raw: "", final: "")
        try insert(8, time: now, raw: "", final: "Text only", rate: 0)
        try insert(9, time: now, raw: "\u{e9}", final: "Same")
        try insert(10, time: now, raw: "e\u{301}", final: "Same")
        try sql("UPDATE transcripts SET app_bundle='',model_name='',cleanup_ms=0 WHERE id=5")

        // Schema and entries have not been checkpointed. Compare the source
        // main file, WAL and live index byte-for-byte across the whole call.
        let original = try SourceStore(profile)
        try expect(original.frontier != nil)
        let names = try profile.names()
        let files = [SourceStore.main, SourceStore.wal, SourceStore.shm]
        let before = try files.map { try read(profile, $0) }
        let (view, counts) = try project()
        try original.verify(profile)
        try expect(profile.names() == names)
        try expect(files.map { try read(profile, $0) } == before)
        try expect(counts.entries == 6 && counts.recordings == 2 && counts.recordingBytes == 96)
        try expect(counts.cancelled == 1 && counts.blank == 1 && counts.duplicates == 2)
        try expect(counts.missingAudio == 1 && counts.expired == 0)
        try expect(view.names() == ["settings.json", "history.json", "history-audio"])
        let bytes = try read(view, "history.json")
        let history = try JSONDecoder().decode(FixtureHistory.self, from: bytes)
        let settings = try JSONDecoder().decode(FixtureSettings.self, from: read(view, "settings.json"))
        try expect(settings.history_retention == "forever" && settings.labs.keep_recordings)
        try expect(history.version == 1 && history.next_id == 11)
        try expect(history.entries.map(\.id) == [2, 4, 5, 8, 9, 10])
        try expect(!String(decoding: bytes, as: UTF8.self).contains("withheld"))
        try expect(!String(decoding: bytes, as: UTF8.self).contains(profile.path))
        let first = history.entries[0]
        try expect(first.raw_text == raw && first.final_text == "Example." && first.timestamp_ms == old)
        try expect(first.model == "sample" && first.application == "org.example")
        try expect(first.audio_ms == 1950 && first.inference_ms == 23 && first.total_ms == nil)
        try expect(first.processing?.latency_ms == 7 && history.entries[2].processing == nil)
        try expect(history.entries[2].model == nil && history.entries[2].application == nil)
        try expect(history.entries[3].recording_bytes == nil)
        try expect(history.entries.allSatisfy { $0.kind == "dictation" && $0.cancelled != true })
        guard let wav = try view.child("history-audio") else { throw Failure(line: #line) }
        try expect(wav.names() == ["2.wav", "4.wav"])
        for item in history.entries where item.recording_bytes != nil {
            let leaf = "\(item.id).wav"
            try expect(item.recording_bytes == 48 && read(wav, leaf) == read(audio, "rec-" + leaf))
            try expect(wav.entry(leaf)?.identity != audio.entry("rec-" + leaf)?.identity)
        }
        try expect(RustView.response(["--profile", profile.path, "--output", view.path]).0 != 0)
        try expect(read(view, "history.json") == bytes)
        try sql("DELETE FROM transcripts WHERE id<=4")
        try refuse { try original.verify(profile) }
        let (fresh, changed) = try project()
        try expect(changed.entries == 4 && changed.recordings == 0)
        try expect(fresh.names() == ["history.json", "settings.json"])
        let textOnly = try JSONDecoder().decode(FixtureSettings.self, from: read(fresh, "settings.json"))
        try expect(!textOnly.labs.keep_recordings)
        try sql("INSERT INTO settings VALUES('history_retention','7d')")
        try insert(11, time: old, raw: "old", final: "expired")
        let (weekly, filtered) = try project()
        try expect(filtered.entries == 4 && filtered.expired == 1)
        let week = try JSONDecoder().decode(FixtureSettings.self, from: read(weekly, "settings.json"))
        try expect(week.history_retention == "week")
        try sql("UPDATE settings SET value='off'")
        try expect(project().1.entries == 0)
        try closeCheckpointedFixture()
        try expect(profile.entry(SourceStore.wal) == nil)
        try expect(project().1.entries == 0)
    }

    func safeguards() throws {
        let parent = try scratch()
        try expect(RustView.response(["--profile", profile.path, "--profile", profile.path]).0 != 0)
        try expect(RustView.response(["--profile", profile.path, "--output", "sample"]).0 != 0)
        try expect(RustView.response(["--profile", profile.path, "--output", profile.path + "/view"]).0 != 0)
        try expect(RustView.response(["--profile", profile.path, "--output", parent.path + "/../view"]).0 != 0)
        try expect(chmod(parent.path, 0o755) == 0)
        try expect(RustView.response(args(parent)).0 != 0)
        try expect(chmod(parent.path, 0o700) == 0)
        try parent.save("existing", Data([1]))
        try expect(RustView.response(args(parent)).0 != 0)
        try expect(parent.names() == ["existing"])
        let interrupted = try scratch()
        let stage = try Stage(interrupted)
        try stage.save(history: Data([1]), settings: Data([2]))
        try refuse { try stage.publish("view") { throw ViewError.changed } }
        try expect(chmod(stage.root.path + "/history.json", 0o644) == 0)
        try refuse { try stage.publish("view") {} }
        stage.discard()
        try expect(interrupted.names().isEmpty)
        // Synthetic stat values check link rejection without ever making links.
        var s = stat()
        s.st_uid = geteuid()
        s.st_mode = mode_t(S_IFREG) | 0o600
        s.st_nlink = 2
        try refuse { _ = try Stamp(s, directory: false) }
        s.st_mode = mode_t(S_IFLNK) | 0o600
        s.st_nlink = 1
        try refuse { _ = try Stamp(s, directory: false) }
        try insert(1, time: now, raw: "sample", final: "sample", rate: 16_000)
        let wav = audio.path + "/rec-1.wav"
        for (path, mode) in [(profile.path, 0o700), (dbPath, 0o600), (dbPath + "-wal", 0o600),
                             (dbPath + "-shm", 0o600), (audio.path, 0o700), (wav, 0o600)] {
            try expect(chmod(path, mode_t(mode | 0o044)) == 0)
            try rejected()
            try expect(chmod(path, mode_t(mode)) == 0)
        }
        try expect(project().1.recordings == 1)
        try sql("UPDATE transcripts SET audio_bytes=52")
        try rejected()
        try sql("UPDATE transcripts SET audio_bytes=48, audio_path='../sample.wav'")
        try rejected()
        try sql("UPDATE transcripts SET audio_bytes=0, audio_path='', asr_ms=-1")
        try rejected()
        try sql("UPDATE transcripts SET asr_ms=0,raw_text=char(0)")
        try rejected()
        try sql("UPDATE transcripts SET raw_text=hex(zeroblob(8200))")
        try rejected()
        try sql("UPDATE transcripts SET raw_text='restored'")
        try sql("INSERT INTO settings VALUES('history_retention','unknown')")
        try rejected()
        try sql("DELETE FROM settings")
        try sql("PRAGMA user_version=4")
        try rejected()
        try sql("PRAGMA user_version=3")
        try insert(2, time: now, raw: "test", final: "wave", rate: 16_000)
        try Data(repeating: 0, count: 48).write(to: URL(fileURLWithPath: audio.path + "/rec-2.wav"))
        try rejected()
        try sql("DELETE FROM transcripts")
        try closeCheckpointedFixture()
        try expect(project().1.entries == 0)
        try profile.save(SourceStore.wal, Data([0]))
        try rejected()
        try expect(unlinkat(profile.fd, SourceStore.wal, 0) == 0)
        try profile.save(SourceStore.journal, Data([0]))
        try rejected()
    }
}

@main
struct SyntheticTests {
    static func exercise() throws {
        let fm = FileManager.default
        let temporary = ProcessInfo.processInfo.environment["TMPDIR"] ?? fm.temporaryDirectory.path
        guard let physical = realpath(temporary, nil) else { throw Failure(line: #line) }
        defer { free(physical) }
        let temp = URL(fileURLWithPath: String(cString: physical), isDirectory: true)
            .appendingPathComponent(UUID().uuidString)
        try fm.createDirectory(at: temp, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer { try? fm.removeItem(at: temp) }
        let root = try Directory(temp.path)
        try Fixture(root.create("snapshot")).snapshot()
        try Fixture(root.create("guards")).safeguards()
    }

    static func main() {
        _ = umask(0o077)
        do {
            try exercise()
            print(#"{"errors":0,"suites":2}"#)
        } catch {
            let line = (error as? Failure)?.line ?? 0
            print("{\"errors\":1,\"line\":\(line)}")
            exit(1)
        }
    }
}
#endif
