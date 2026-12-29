import Darwin
import Foundation

struct Options {
    let profile: Directory
    let parent: Directory
    let leaf: String

    init(_ args: [String]) throws {
        guard args.count == 4, Set([args[0], args[2]]) == ["--profile", "--output"] else {
            throw ViewError.usage
        }
        let source = args[0] == "--profile" ? args[1] : args[3]
        let output = args[0] == "--output" ? args[1] : args[3]
        guard source.hasSuffix("/Library/Application Support/Hex Metal"),
              output.hasPrefix("/"), let slash = output.lastIndex(of: "/") else {
            throw ViewError.usage
        }
        let folder = String(output[..<slash])
        let name = String(output[output.index(after: slash)...])
        try Directory.leaf(name)
        let components = output.lowercased().split(separator: "/")
        let excluded: Set<Substring> = ["applications", "application support", "mobile documents", "cloudstorage"]
        try check(!components.contains { $0.hasSuffix(".app") || excluded.contains($0) }, .unsafe)
        let root = try Directory(source)
        let scratch = try Directory(folder)
        try check(!scratch.lineage.contains(root.identity) && !root.lineage.contains(scratch.identity), .unsafe)
        try check(try scratch.names().isEmpty, .unsafe)
        profile = root
        parent = scratch
        leaf = name
    }
}

// Stage under the caller's empty, private parent. Publish the entire directory
// with one exclusive rename. Never recursively delete a caller-supplied path.
final class Stage {
    let root: Directory
    private let parent: Directory
    private let temporary = ".hex-rust-view-" + UUID().uuidString
    private var published = false
    private var audio: Directory?
    private var names = Set<String>()
    private var jsonFiles = [String: Stamp]()
    private var audioFiles = [String: Stamp]()

    init(_ parent: Directory) throws {
        self.parent = parent
        root = try parent.create(temporary)
    }

    func removeDatabase() throws {
        for name in SourceStore.files {
            guard try root.entry(name) != nil else { continue }
            try check(unlinkat(root.fd, name, 0) == 0, .io)
        }
        try check(try root.names().isEmpty, .unsafe)
    }

    func save(history: Data, settings: Data) throws {
        jsonFiles["history.json"] = try root.save("history.json", history)
        jsonFiles["settings.json"] = try root.save("settings.json", settings)
    }

    func add(_ recording: Recording, id: Int64) throws {
        if audio == nil { audio = try root.create("history-audio") }
        guard let audio else { throw ViewError.io }
        let name = "\(id).wav"
        try check(names.insert(name).inserted)
        let input = try recording.directory.open(recording.name, expected: recording.stamp)
        audioFiles[name] = try audio.replicate(name, from: input, stamp: recording.stamp)
    }

    func publish(_ leaf: String, recheckSource: () throws -> Void) throws {
        var expected: Set<String> = ["history.json", "settings.json"]
        try check(Set(jsonFiles.keys) == expected, .changed)
        for (file, info) in jsonFiles { try check(try root.entry(file) == info, .changed) }
        if let audio {
            try check(try audio.names() == names && audioFiles.count == names.count, .changed)
            for (file, info) in audioFiles { try check(try audio.entry(file) == info, .changed) }
            expected.insert("history-audio")
        }
        try check(try root.names() == expected && parent.names() == [temporary], .changed)
        try recheckSource()
        try check(renameatx_np(parent.fd, temporary, parent.fd, leaf, UInt32(RENAME_EXCL)) == 0, .io)
        published = true
    }

    func discard() {
        if published { return }
        if let audio {
            for name in names { _ = unlinkat(audio.fd, name, 0) }
            if (try? root.entry("history-audio", directory: true)?.identity) == audio.identity {
                _ = unlinkat(root.fd, "history-audio", AT_REMOVEDIR)
            }
        }
        for name in SourceStore.files + ["history.json", "settings.json"] {
            _ = unlinkat(root.fd, name, 0)
        }
        if (try? parent.entry(temporary, directory: true)?.identity) == root.identity {
            _ = unlinkat(parent.fd, temporary, AT_REMOVEDIR)
        }
    }
}

enum RustView {
    static func now() -> Int64 { Int64(Date().timeIntervalSince1970 * 1000) }

    static func run(_ arguments: [String]) throws -> Counts {
        try check(getuid() == geteuid() && getgid() == getegid(), .unsafe)
        let options = try Options(arguments)
        let source = try SourceStore(options.profile)
        let stage = try Stage(options.parent)
        defer { stage.discard() }
        let view = try source.read(options.profile, in: stage.root) { db in
            try Projection(db, root: options.profile, now: now())
        }
        try stage.removeDatabase()
        try view.write(to: stage)
        try stage.publish(options.leaf) {
            try view.verify(now: now())
            try source.verify(options.profile)
        }
        return view.counts
    }

    static func response(_ arguments: [String]) -> (Int32, String) {
        do {
            let counts = try run(arguments)
            let bytes = try JSONEncoder().encode(counts)
            return (0, String(decoding: bytes, as: UTF8.self))
        } catch {
            // No interpolation of system errors, SQL diagnostics or arguments.
            switch error {
            case ViewError.usage: return (2, #"{"errors":1,"usage":1}"#)
            case ViewError.unsafe: return (1, #"{"errors":1,"unsafe":1}"#)
            case ViewError.changed: return (1, #"{"errors":1,"changed":1}"#)
            case ViewError.limit: return (1, #"{"errors":1,"limit":1}"#)
            case ViewError.invalid: return (1, #"{"errors":1,"invalid":1}"#)
            case ViewError.database: return (1, #"{"errors":1,"database":1}"#)
            default: return (1, #"{"errors":1,"io":1}"#)
            }
        }
    }
}

#if !HEX_RUST_VIEW_TESTS
@main
struct ViewCommand {
    static func main() {
        _ = umask(0o077)
        let (code, summary) = RustView.response(Array(CommandLine.arguments.dropFirst()))
        print(summary)
        exit(code)
    }
}
#endif
