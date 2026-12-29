import Foundation

struct SourceSpec: Codable {
    enum Kind: String, Codable { case rust, blood }
    let kind: Kind
    let name: String
    let root: String

    func validate() throws {
        try require((1...64).contains(name.utf8.count) && name != "." && name != "..", .usage)
        try require(name.utf8.allSatisfy {
            (65...90).contains($0) || (97...122).contains($0) ||
            (48...57).contains($0) || [45, 46, 95].contains($0)
        }, .usage)
    }
}

struct Transcript: Codable {
    static let names = [
        "created_ms", "raw_text", "final_text", "app_bundle", "model_name",
        "duration_ms", "asr_ms", "word_count", "audio_path", "audio_bytes",
        "prev_final_text", "cleanup_ms", "prev_raw_text", "prev_model_name", "prev_asr_ms"
    ]
    static let columns = names.joined(separator: ",")
    static let assignments = names.map { $0 + "=?" }.joined(separator: ",")
    static let placeholders = names.map { _ in "?" }.joined(separator: ",")

    let created: Int64
    let raw: String
    let final: String
    let application: String
    let model: String
    let duration: Int64
    let inference: Int64
    let words: Int64
    var audioPath = ""
    var audioBytes: Int64 = 0
    var previous = ""
    var cleanup: Int64 = 0
    var previousRaw = ""
    var previousModel = ""
    var previousInference: Int64 = -1

    var values: SQLRow {
        [.int(created), .text(raw), .text(final), .text(application), .text(model),
         .int(duration), .int(inference), .int(words), .text(audioPath), .int(audioBytes),
         .text(previous), .int(cleanup), .text(previousRaw), .text(previousModel),
         .int(previousInference)]
    }

    func signature() throws -> String { digest(try json(self)) }

    // Identical wording on different occasions must remain separate. Labels,
    // timing measurements and optional metadata may differ across adapters.
    var fingerprint: String {
        digest("\(created):\(raw.utf8.count):\(raw)\(final)")
    }

    static func fromSQL(_ row: SQLRow) throws -> Self {
        try require(row.count == names.count)
        return try Self(
            created: row[0].number(), raw: row[1].string(), final: row[2].string(),
            application: row[3].string(), model: row[4].string(),
            duration: row[5].number(), inference: row[6].number(), words: row[7].number(),
            audioPath: row[8].string(), audioBytes: row[9].number(), previous: row[10].string(),
            cleanup: row[11].number(), previousRaw: row[12].string(),
            previousModel: row[13].string(), previousInference: row[14].number())
    }

    func validate() throws {
        try require(created > 0 && duration >= 0 && inference >= 0 && cleanup >= 0)
        try require(words >= 0 && audioBytes >= 0 && previousInference >= -1)
        for value in values {
            if case .text(let text) = value { try require(!text.utf8.contains(0)) }
        }
    }

    static func countWords(_ string: String) -> Int64 {
        var count: Int64 = 0
        var inWord = false
        for byte in string.utf8 {
            let space = byte == 32 || byte == 9 || byte == 10 || byte == 13
            if !space && !inWord { count += 1 }
            inWord = !space
        }
        return count
    }
}

struct Incoming {
    let source: String
    let key: String
    let value: Transcript
    let metadata: String
    let audioDirectory: Directory?
    let audioLeaf: String
    let declaredBytes: Int64
    let rejectedLink: Bool
    let cancelled: Bool

    init(source: Source, id: Int64, row: Transcript, metadata: String, cancelled: Bool = false) throws {
        try require(id > 0)
        try row.validate()
        self.source = source.spec.name
        key = digest("\(source.spec.kind.rawValue)|\(source.spec.name)|\(id)|\(row.created)")
        self.metadata = metadata
        self.cancelled = cancelled
        audioDirectory = source.audio
        declaredBytes = row.audioBytes
        audioLeaf = source.spec.kind == .rust ? "\(id).wav" : "rec-\(id).wav"
        // The path in a Blood record is only an assertion. Never use it as
        // an input path, even when an archived database has been relocated.
        let expected = source.root.path + "/recordings/" + audioLeaf
        rejectedLink = source.spec.kind == .blood &&
            (row.audioBytes > 0 || !row.audioPath.isEmpty) &&
            (!row.audioPath.utf8.elementsEqual(expected.utf8) || row.audioBytes == 0)
        var textOnly = row
        textOnly.audioBytes = 0
        textOnly.audioPath = ""
        value = textOnly
    }
}

private struct RustHistory: Decodable {
    let version: Int
    let next_id: Int64
    let entries: [Entry]

    struct Processing: Decodable { let latency_ms: Int64? }
    struct Version: Decodable {
        let raw_text: String
        let final_text: String
        let model: String?
    }
    struct Entry: Decodable {
        let id: Int64
        let timestamp_ms: Int64
        let raw_text: String
        let final_text: String
        let application: String?
        let model: String?
        let audio_ms: Int64?
        let inference_ms: Int64?
        let recording_bytes: Int64?
        let cancelled: Bool?
        let processing: Processing?
        let versions: [Version]?

        func transcript() -> Transcript {
            let prior = versions?.first
            return Transcript(created: timestamp_ms, raw: raw_text, final: final_text,
                              application: application ?? "", model: model ?? "",
                              duration: audio_ms ?? 0, inference: inference_ms ?? 0,
                              words: Transcript.countWords(final_text),
                              audioBytes: recording_bytes ?? 0, previous: prior?.final_text ?? "",
                              cleanup: processing?.latency_ms ?? 0,
                              previousRaw: prior?.raw_text ?? "", previousModel: prior?.model ?? "",
                              previousInference: prior == nil ? -1 : 0)
        }
    }
}

struct Source {
    let spec: SourceSpec
    let root: Directory
    let audio: Directory?
    let revision: String
    let store: StoreFiles?
    let jsonFile: FileStamp?

    init(_ spec: SourceSpec, audioEnabled: Bool) throws {
        try spec.validate()
        self.spec = spec
        let directory = try Directory(spec.root)
        root = directory
        let folder = spec.kind == .rust ? "history-audio" : "recordings"
        audio = audioEnabled ? try directory.child(folder) : nil
        let history: String
        switch spec.kind {
        case .rust:
            guard let stamp = try directory.entry("history.json") else { throw Failure.io }
            jsonFile = stamp
            store = nil
            history = stamp.revision
        case .blood:
            let files = try StoreFiles(directory, strict: false)
            store = files
            jsonFile = nil
            history = files.revision
        }
        let audioStamp = try audio?.handle.stamp(directory: true).revision ?? "-"
        revision = digest("\(spec.kind.rawValue)|\(root.identity)|\(history)|\(audioEnabled)|\(audioStamp)")
    }

    func read() throws -> [Incoming] {
        try root.validate()
        if let store {
            return try store.snapshot { db in
                try require(try db.count("""
                    SELECT count(*) FROM sqlite_master WHERE name='transcripts' AND type='table'
                    AND upper(sql) NOT LIKE 'CREATE VIRTUAL%'
                    """) == 1)
                let columns = try Set(db.query("SELECT cid,name FROM pragma_table_info('transcripts')").map { try $0[1].string() })
                let defaults = ["''", "0", "''", "0", "''", "''", "-1"]
                let fields = try Transcript.names.enumerated().map { index, name -> String in
                    if columns.contains(name) { return name }
                    try require(index >= 8, .invalid)
                    return defaults[index - 8]
                }
                let select = "SELECT id," + fields.joined(separator: ",") + " FROM transcripts ORDER BY id"
                return try db.query(select).map { row in
                    let text = try Transcript.fromSQL(Array(row.dropFirst()))
                    let id = try row[0].number()
                    return try Incoming(source: self, id: id, row: text, metadata: json(text))
                }
            }
        }
        // Rust caps text at 16 MiB before JSON escaping, plus per-entry labels.
        let bytes = try root.read("history.json", limit: 208 * 1024 * 1024)
        try require(try root.entry("history.json") == jsonFile, .busy)
        let file = try JSONDecoder().decode(RustHistory.self, from: bytes)
        try require(file.version == 1 && file.next_id > 0 && file.entries.count <= 10_000)
        guard let document = try JSONSerialization.jsonObject(with: bytes) as? [String: Any],
              let records = document["entries"] as? [[String: Any]],
              file.entries.count == records.count else { throw Failure.invalid }
        var seen = Set<Int64>()
        return try zip(file.entries, records).map { entry, original in
            try require(seen.insert(entry.id).inserted)
            // Retain fields that have no Blood equivalent, including previous
            // versions, kind, processing, language and text timestamps.
            let data = try JSONSerialization.data(withJSONObject: original, options: [.sortedKeys])
            return try Incoming(source: self, id: entry.id, row: entry.transcript(),
                                metadata: String(decoding: data, as: UTF8.self),
                                cancelled: entry.cancelled ?? false)
        }
    }
}
