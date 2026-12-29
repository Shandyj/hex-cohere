import Darwin
import Foundation

// Serialize offers and swaps across multiple copies of the app. Reverify the
// complete signed high-water record on every read. A bad record is an error.
final class UpdateStore {
    private let record: URL
    private let directory: Int32

    init(profile: URL) throws {
        let updates = profile.appendingPathComponent("blood-beta-updates", isDirectory: true)
        guard profile.path == profile.resolvingSymlinksInPath().path,
              try fileInfo(profile).st_uid == geteuid(),
              mkdir(updates.path, 0o700) == 0 || errno == EEXIST else { throw UpdateError.storage }
        let info = try fileInfo(updates)
        guard info.st_mode & S_IFMT == S_IFDIR, info.st_uid == geteuid(), info.st_mode & 0o077 == 0
        else { throw UpdateError.storage }
        let fd = open(updates.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard fd >= 0 else { throw UpdateError.storage }
        guard flock(fd, LOCK_EX | LOCK_NB) == 0 else {
            close(fd)
            throw UpdateError.storage
        }
        directory = fd
        record = updates.appendingPathComponent("highest.update")
    }

    deinit { close(directory) }

    private func previous(key: String) throws -> Offer? {
        var info = stat()
        if lstat(record.path, &info) != 0 {
            if errno == ENOENT { return nil }
            throw UpdateError.storage
        }
        try plainFile(record, limit: Int64(Channel.maxEnvelope))
        return try Offer(Data(contentsOf: record), key: key)
    }

    func check(_ data: Data, installed: Distribution, expected: String?) throws -> Offer? {
        let current = try Offer(data, key: installed.key)
        let old = try previous(key: installed.key)
        let available = try current.isNewer(than: installed, previous: old)
        if old?.envelope != current.envelope {
            try current.envelope.write(to: record, options: .atomic)
        }
        if let expected {
            guard available, old?.token == expected, current.token == expected else { throw UpdateError.changed }
        }
        return available ? current : nil
    }

    func confirm(_ offer: Offer, installed: Distribution) throws {
        guard let previous = try previous(key: installed.key), previous.envelope == offer.envelope,
              try offer.isNewer(than: installed, previous: previous) else { throw UpdateError.stale }
    }
}

func swapBundles(_ first: URL, _ second: URL) throws {
    guard renamex_np(first.path, second.path, UInt32(RENAME_SWAP)) == 0 else { throw UpdateError.storage }
}

// A private sibling ensures a single same-filesystem exchange. There is no
// copy/delete fallback. On failed rollback neither location may be removed.
func install(_ offer: Offer, at root: URL, current: VerifiedApp, store: UpdateStore,
             fetch: (URL, Int) throws -> Data, verify: (URL) throws -> VerifiedApp,
             awaitApply: () throws -> Bool, swap: (URL, URL) throws -> Void = swapBundles) throws -> Bool {
    let parent = root.deletingLastPathComponent()
    let stage = parent.appendingPathComponent(".hex-metal-update-\(UUID().uuidString)", isDirectory: true)
    var discard = false
    defer { if discard { try? FileManager.default.removeItem(at: stage) } }
    let candidate = stage.appendingPathComponent(Channel.app, isDirectory: true)
    let release = offer.release
    try autoreleasepool {
        let zip = try fetch(release.asset, release.size)
        try release.validateAsset(zip)
        guard mkdir(stage.path, 0o700) == 0 else { throw UpdateError.storage }
        discard = true
        try unpack(zip, into: stage)
    }
    let replacement = try verify(candidate)
    try replacement.requireSuccessor(of: current, release: release)
    guard try awaitApply() else { return false }
    // The user may have waited hours, edited the stage or replaced the app.
    try store.confirm(offer, installed: current.distribution)
    guard try verify(root) == current, try verify(candidate) == replacement else { throw UpdateError.identity }
    try swap(root, candidate)
    do {
        guard try verify(root) == replacement else { throw UpdateError.identity }
    } catch {
        do {
            try swap(root, candidate)
            guard try verify(root) == current else { throw UpdateError.identity }
        } catch {
            discard = false
            throw UpdateError.rollback
        }
        throw UpdateError.identity
    }
    return true
}

func isApply(_ data: Data) -> Bool { data == Data("APPLY\n".utf8) }

enum Command: Equatable {
    case probe
    case check
    case stage(String)

    init(_ args: [String]) throws {
        if args == ["--probe"] { self = .probe }
        else if args == ["--check"] { self = .check }
        else if args.count == 2 && args[0] == "--stage" && lowerHex(args[1], count: 64) { self = .stage(args[1]) }
        else { throw UpdateError.ineligible }
    }
}

func runUpdate(_ command: Command, root: URL, installed: VerifiedApp, profile: URL,
               fetch: (URL, Int) throws -> Data, verify: (URL) throws -> VerifiedApp,
               emit: (String) throws -> Void, input: () throws -> Data) throws {
    if command == .probe { return try emit("ELIGIBLE") }
    let store = try UpdateStore(profile: profile)
    let token: String?
    if case .stage(let expected) = command { token = expected } else { token = nil }
    let data = try fetch(Channel.feed, Channel.maxEnvelope)
    guard let offer = try store.check(data, installed: installed.distribution, expected: token)
    else { return try emit("UP_TO_DATE") }
    let version = offer.release.version
    if token == nil { return try emit("AVAILABLE\t\(version)\t\(offer.token)") }
    let applied = try install(offer, at: root, current: installed, store: store, fetch: fetch, verify: verify,
                              awaitApply: {
        try emit("STAGED\t\(version)")
        return try isApply(input())
    })
    if applied { try emit("APPLIED\t\(version)") }
}

#if !UPDATE_FIXTURES && !UPDATE_READBACK
@main
enum UpdateMain {
    static func emit(_ line: String) throws {
        try FileHandle.standardOutput.write(contentsOf: Data((line + "\n").utf8))
    }

    static func input() throws -> Data {
        var bytes = Data()
        while bytes.count < 7 {
            guard let chunk = try FileHandle.standardInput.read(upToCount: 7 - bytes.count), !chunk.isEmpty else { break }
            bytes.append(chunk)
        }
        return bytes
    }

    static func main() {
        umask(0o077)
        signal(SIGPIPE, SIG_IGN)
        do {
            let command = try Command(Array(CommandLine.arguments.dropFirst()))
            let (root, installed) = try runningInstallation()
            guard let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            else { throw UpdateError.storage }
            try runUpdate(command, root: root, installed: installed,
                          profile: support.appendingPathComponent("Hex Metal", isDirectory: true),
                          fetch: download, verify: verifyBundle, emit: emit, input: input)
        } catch {
            let message = (error as? UpdateError)?.rawValue ?? "Update failed"
            try? emit("ERROR\t\(message)")
            exit(1)
        }
    }
}
#endif
