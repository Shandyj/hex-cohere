import Foundation

struct Counts: Codable {
    var entries = 0
    var recordings = 0
    var recordingBytes: Int64 = 0
    var missingAudio = 0
    var cancelled = 0
    var blank = 0
    var expired = 0
    var duplicates = 0
    var errors = 0
}

struct Retention {
    let name: String
    let days: Int64?

    init(_ slug: String) throws {
        switch slug {
        case "forever": (name, days) = ("forever", nil)
        case "30d": (name, days) = ("month", 30)
        case "7d": (name, days) = ("week", 7)
        case "24h", "1d": (name, days) = ("day", 1)
        case "off", "none": (name, days) = ("off", 0)
        default: throw ViewError.invalid
        }
    }

    func allows(_ timestamp: Int64, now: Int64) -> Bool {
        guard let days else { return true }
        return days > 0 && timestamp >= now - days * 86_400_000
    }
}

private struct Processing: Encodable {
    let profile = "Processing"
    let latency_ms: Int64
}

private struct Entry: Encodable {
    let id: Int64
    let timestamp_ms: Int64
    let kind = "dictation"
    let raw_text: String
    let final_text: String
    let application: String?
    let model: String?
    let audio_ms: Int64
    let inference_ms: Int64
    let processing: Processing?
    let recording_bytes: Int64?
    // Blood has no end-to-end clock. Absent total_ms defaults to 0 in v1.
}

private struct History: Encodable {
    let version = 1
    let next_id: UInt64
    let entries: [Entry]
}

private struct Preferences: Encodable {
    struct Labs: Encodable {
        let keep_recordings: Bool
    }

    let history_retention: String
    let labs: Labs
}

// Byte equality matches the canonical library even for canonically equivalent
// Unicode spellings. Swift String equality alone would collapse them.
private struct Key: Hashable {
    let created: Int64
    let raw: Data
    let final: Data
}

struct Recording {
    let directory: Directory
    let name: String
    let stamp: Stamp

    static let limit: Int64 = 512 * 1024 * 1024

    static func find(_ root: Directory, in dir: Directory?, id: Int64, path: String,
                     size: Int64, counts: inout Counts) throws -> Recording? {
        if path.isEmpty && size == 0 { return nil }
        let name = "rec-\(id).wav"
        let expected = root.path + "/recordings/" + name
        // Database strings are assertions only. No path from a row is opened.
        try check(expected.utf8.elementsEqual(path.utf8), .unsafe)
        try check(size > 44 && size <= limit && size % 2 == 0)
        guard let dir, let info = try dir.entry(name) else {
            counts.missingAudio += 1
            return nil
        }
        try check(info.size == size)
        let header = try dir.open(name, expected: info).read(44)
        func field(_ offset: Int, _ width: Int) -> Int64 {
            var n: Int64 = 0
            for i in 0..<width { n |= Int64(header[offset + i]) << (i * 8) }
            return n
        }
        try check(header[0..<4].elementsEqual("RIFF".utf8) && field(4, 4) == size - 8)
        try check(header[8..<16].elementsEqual("WAVEfmt ".utf8) && field(16, 4) == 16)
        let rate = field(24, 4)
        try check(field(20, 2) == 1 && field(22, 2) == 1 && (rate == 16_000 || rate == 48_000))
        try check(field(28, 4) == rate * 2 && field(32, 2) == 2 && field(34, 2) == 16)
        try check(header[36..<40].elementsEqual("data".utf8) && field(40, 4) == size - 44)
        return Recording(directory: dir, name: name, stamp: info)
    }

    func verify() throws {
        try check(try directory.entry(name) == stamp, .changed)
    }

    func sameBytes(as other: Recording) throws -> Bool {
        guard stamp.size == other.stamp.size else { return false }
        let a = try directory.open(name, expected: stamp)
        let b = try other.directory.open(other.name, expected: other.stamp)
        var offset: Int64 = 0
        while offset < stamp.size {
            let n = Int(min(stamp.size - offset, 256 * 1024))
            if try a.read(n, at: offset) != b.read(n, at: offset) { return false }
            offset += Int64(n)
        }
        return true
    }
}

struct Projection {
    private struct Item {
        let entry: Entry
        let recording: Recording?
    }

    private let retention: Retention
    private var items = [Item]()
    private var observed = [Recording]()
    private(set) var counts = Counts()

    init(_ db: Database, root: Directory, now: Int64) throws {
        let slug = try db.string("SELECT value FROM settings WHERE key='history_retention'")
        retention = try Retention(slug ?? "forever")
        let audio = try root.child("recordings")
        var seen = [Key: [Int]]()
        var textBytes = 0
        var lastID: Int64 = 0
        try db.rows("""
            SELECT id, created_ms, raw_text, final_text, app_bundle, model_name,
                   duration_ms, asr_ms, cleanup_ms, audio_path, audio_bytes
              FROM transcripts ORDER BY id
            """) { row in
            let id = try row.int(0)
            let created = try row.int(1)
            try check(id > lastID && created > 0)
            lastID = id
            guard retention.allows(created, now: now) else {
                counts.expired += 1
                return
            }
            let raw = try row.text(2)
            let final = try row.text(3)
            // Rust history_output doesn't filter or expose cancelled. Never
            // turn Blood's recovery text into a successful result, even --raw.
            guard !final.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                if raw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { counts.blank += 1 }
                else { counts.cancelled += 1 }
                return
            }
            let app = try row.text(4)
            let model = try row.text(5)
            let duration = try row.int(6)
            let inference = try row.int(7)
            let cleanup = try row.int(8)
            try check(duration >= 0 && inference >= 0 && cleanup >= 0)
            try check(raw.utf8.count <= 16_384 && final.utf8.count <= 16_384, .limit)
            try check(app.utf8.count <= 256 && model.utf8.count <= 256, .limit)
            let recording = try Recording.find(root, in: audio, id: id, path: row.text(9),
                                               size: row.int(10), counts: &counts)
            if let recording { observed.append(recording) }
            let entry = Entry(id: id, timestamp_ms: created, raw_text: raw, final_text: final,
                              application: app.isEmpty ? nil : app, model: model.isEmpty ? nil : model,
                              audio_ms: duration, inference_ms: inference,
                              processing: cleanup > 0 ? Processing(latency_ms: cleanup) : nil,
                              recording_bytes: recording?.stamp.size)
            let key = Key(created: created, raw: Data(raw.utf8), final: Data(final.utf8))
            let item = Item(entry: entry, recording: recording)
            // Prefer the complete row. Keep two genuinely different recordings
            // even if the clock and both texts happen to match exactly.
            for index in seen[key] ?? [] {
                if let a = recording, let b = items[index].recording {
                    if try !a.sameBytes(as: b) { continue }
                } else if let recording {
                    items[index] = item
                    counts.recordings += 1
                    counts.recordingBytes += recording.stamp.size
                    try check(counts.recordingBytes <= Recording.limit, .limit)
                }
                counts.duplicates += 1
                return
            }
            textBytes += raw.utf8.count + final.utf8.count
            try check(items.count < 10_000 && textBytes <= 16 * 1024 * 1024, .limit)
            seen[key, default: []].append(items.count)
            items.append(item)
            counts.entries += 1
            if let recording {
                counts.recordings += 1
                counts.recordingBytes += recording.stamp.size
                try check(counts.recordingBytes <= Recording.limit, .limit)
            }
        }
        items.sort { $0.entry.id < $1.entry.id }
    }

    func verify(now: Int64) throws {
        for source in observed { try source.verify() }
        try check(items.allSatisfy { retention.allows($0.entry.timestamp_ms, now: now) }, .changed)
    }

    func write(to stage: Stage) throws {
        let entries = items.map(\.entry)
        let history = History(next_id: UInt64(entries.last?.id ?? 0) + 1, entries: entries)
        let settings = Preferences(history_retention: retention.name,
                                   labs: .init(keep_recordings: counts.recordings > 0))
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        let bytes = try encoder.encode(history)
        // Exact limit in Rust history::read_snapshot, including JSON escaping.
        try check(bytes.count <= 16 * 1024 * 1024 * 6 + 10_000 * (6 * (512 + 1024) + 1024), .limit)
        try stage.save(history: bytes, settings: encoder.encode(settings))
        for item in items {
            if let audio = item.recording { try stage.add(audio, id: item.entry.id) }
        }
    }
}
