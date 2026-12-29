#if UPDATE_FIXTURES
import CryptoKit
import Darwin
import Foundation

struct Failure: Error { let message: String }

func require(_ result: Bool, _ message: String) throws {
    guard result else { throw Failure(message: message) }
}

func reject(_ label: String, _ operation: () throws -> Void) throws {
    do { try operation() }
    catch let failure as Failure { throw failure }
    catch { return }
    throw Failure(message: "accepted " + label)
}

private struct Fixture {
    let signer = Curve25519.Signing.PrivateKey()
    let zip = makeArchive()
    func commit(_ build: Int) -> String { "123456789abc" + String(format: "%028d", build) }
    func tree(_ build: Int) -> String { String(repeating: "a", count: 32) + String(format: "%08d", build) }
    var key: String { hex(signer.publicKey.rawRepresentation) }

    func plist(_ build: Int) -> [String: String] {
        [
            "CFBundleIdentifier": "com.shandyj.hex-metal.blood", "CFBundlePackageType": "APPL",
            "CFBundleName": "Hex Metal", "CFBundleDisplayName": "Hex Metal",
            "CFBundleExecutable": "blood-hex", "HexMetalChannel": "blood-beta",
            "CFBundleVersion": String(build), "CFBundleShortVersionString": "4.0.0-beta.16.\(build)",
            "HexMetalSource": commit(build), "HexMetalTree": tree(build), "HexMetalUpdateKey": key
        ]
    }

    func app(_ build: Int) throws -> VerifiedApp {
        VerifiedApp(distribution: try Distribution(plist: plist(build)), team: "ABCDEFGHIJ", codeHash: Data([UInt8(build)]))
    }

    func json(_ build: Int = 3) -> String {
        let digest = hex(SHA256.hash(data: build == 3 ? zip : Data("zip-\(build)".utf8)))
        let dmg = hex(SHA256.hash(data: Data("image-\(build)".utf8)))
        return """
        {"format":"com.shandyj.hex-metal.blood.arm64.v1","channel":"blood-beta","build":\(build),"tag":"blood-beta-\(build)-123456789abc","version":"4.0.0-beta.16.\(build)","source":"\(commit(build))","tree":"\(tree(build))","size":\(zip.count),"sha256":"\(digest)","dmg_sha256":"\(dmg)"}
        """ + "\n"
    }

    func signed(_ text: String) throws -> Data {
        let bytes = Data(text.utf8)
        let signature = try signer.signature(for: bytes)
        return Data((hex(signature) + "\n").utf8) + bytes
    }

    func offer(_ build: Int = 3) throws -> Offer { try Offer(signed(json(build)), key: key) }
}

private func contract(_ f: Fixture) throws {
    let current = try f.app(2)
    let good = try f.offer()
    try require(good.release.asset.absoluteString ==
                "https://github.com/Shandyj/hex-cohere/releases/download/blood-beta-3-123456789abc/Hex-Metal-4.0.0-beta.16.3-arm64.zip", "asset path")
    try require(Channel.feed.absoluteString ==
                "https://raw.githubusercontent.com/Shandyj/hex-cohere/blood-beta-feed/Hex-Metal-arm64.update", "feed path")
    try require(try good.isNewer(than: current.distribution, previous: good), "retry rejected")
    try require(try !f.offer(2).isNewer(than: current.distribution, previous: nil), "current build")
    try reject("rollback") { _ = try f.offer(1).isNewer(than: current.distribution, previous: nil) }
    try reject("feed replay") { _ = try good.isNewer(than: current.distribution, previous: f.offer(4)) }
    let sameBuild = f.json().replacingOccurrences(of: f.tree(3), with: String(repeating: "b", count: 40))
    try reject("same-build substitution") {
        _ = try Offer(f.signed(sameBuild), key: f.key).isNewer(than: current.distribution, previous: good)
    }
    let regression = f.json(4).replacingOccurrences(of: "16.4", with: "16.1")
    try reject("version regression") {
        _ = try Offer(f.signed(regression), key: f.key).isNewer(than: current.distribution, previous: nil)
    }
    let higher = try f.offer(4)
    for (value, replay) in [(f.commit(4), f.commit(3)), (f.tree(4), f.tree(3)),
                            (higher.release.sha256, good.release.sha256),
                            (higher.release.dmg_sha256, good.release.dmg_sha256)] {
        let reused = f.json(4).replacingOccurrences(of: value, with: replay)
        let parsed = try Offer(f.signed(reused), key: f.key)
        try reject("reused revision or asset") { _ = try parsed.isNewer(than: current.distribution, previous: good) }
    }
    let bytes = good.envelope
    var badSignature = bytes
    badSignature[0] = bytes[0] == 97 ? 98 : 97
    var badJSON = bytes
    badJSON[134] ^= 1
    for corrupt in [badSignature, badJSON, Data(bytes.dropLast()), Data(bytes.dropFirst()),
                    Data(repeating: 65, count: 128) + bytes.dropFirst(128), bytes + Data([10])] {
        try reject("corrupt envelope") { _ = try Offer(corrupt, key: f.key) }
    }
    try reject("unrelated test signer") { _ = try Offer(bytes, key: Fixture().key) }
    try reject("all-zero pin") { _ = try Offer(bytes, key: String(repeating: "0", count: 64)) }
    let json = f.json()
    for (from, to) in [
        ("blood-beta\"", "cohere-dev\""), ("blood-beta-3-", "blood-beta-4-"),
        ("arm64.v1", "x86_64.v1"), ("4.0.0-beta.16.3", "../escape"),
        ("4.0.0-beta.16.3", "4.0.0-beta.16.03"), ("\"build\":3", "\"build\":3.0"),
        ("\"build\":3", "\"build\":3,\"build\":3"), ("\"build\":3", "\"build\":3,\"url\":\"x\""),
        ("\"build\":3", "\"build\": 3"), ("\"size\":\(f.zip.count)", "\"size\":0"),
        ("\"size\":\(f.zip.count)", "\"size\":999999999"), ("\"tree\":\"a", "\"tree\":\"A"),
        ("\"dmg_sha256\"", "\"other\""), ("\"sha256\":\"", "\"sha256\":\"0"), ("\n", "\r\n")
    ] {
        let changed = json.replacingOccurrences(of: from, with: to)
        try require(changed != json, "ineffective mutation")
        try reject("malformed signed fields") { _ = try Offer(f.signed(changed), key: f.key) }
    }
    try reject("no final newline") { _ = try Offer(f.signed(String(json.dropLast())), key: f.key) }
    try reject("zero build") { _ = try f.offer(0) }
    try good.release.validateAsset(f.zip)
    try reject("truncated asset") { try good.release.validateAsset(f.zip.dropLast()) }
    try reject("wrong digest") { try good.release.validateAsset(Data(repeating: 0, count: f.zip.count)) }
    let cdn = URL(string: "https://release-assets.githubusercontent.com/asset")!
    try require(allowedRedirect(cdn, asset: true, redirects: 0), "release redirect")
    try require(!allowedRedirect(cdn, asset: false, redirects: 0), "redirected feed")
    try require(!allowedRedirect(cdn, asset: true, redirects: 1), "redirect chain")
    for url in ["http://release-assets.githubusercontent.com/asset", "https://example.invalid/asset",
                "https://a@release-assets.githubusercontent.com/asset", "https://objects.githubusercontent.com:8080/asset"] {
        try require(!allowedRedirect(URL(string: url)!, asset: true, redirects: 0), "untrusted redirect")
    }
    for args in [["--check", "extra"], ["--stage"], ["--stage", "../other"], ["--probe", "extra"], ["--apply"]] {
        try reject("CLI override") { _ = try Command(args) }
    }
    try require(try Command(["--stage", good.token]) == .stage(good.token), "offer token argument")
}

private func identities(_ f: Fixture, in temp: URL) throws {
    let fm = FileManager.default
    let current = try f.app(2)
    let next = try f.app(3)
    let offer = try f.offer()
    for key in f.plist(2).keys {
        var missing = f.plist(2)
        missing.removeValue(forKey: key)
        try reject("missing metadata") { _ = try Distribution(plist: missing) }
    }
    for (name, value) in [("HexMetalChannel", "cohere-dev"), ("CFBundleIdentifier", "anomaly.hex"),
                          ("CFBundleVersion", "0"), ("CFBundleExecutable", "hex"), ("HexMetalUpdateKey", "local")] {
        var wrong = f.plist(2)
        wrong[name] = value
        try reject("wrong metadata") { _ = try Distribution(plist: wrong) }
    }
    var community = f.plist(4)
    community["HexMetalSigner"] = BloodSigner.mode
    try reject("other manifest key") { _ = try Distribution(plist: community) }
    community["HexMetalUpdateKey"] = BloodSigner.key
    try require(try Distribution(plist: community).community, "missing pinned signer")
    community["CFBundleVersion"] = "3"
    try reject("before channel floor") { _ = try Distribution(plist: community) }
    community["CFBundleVersion"] = "4"
    community["HexMetalSigner"] = "unknown"
    try reject("unknown signing policy") { _ = try Distribution(plist: community) }
    let wrongTeam = VerifiedApp(distribution: next.distribution, team: "0123456789", codeHash: next.codeHash)
    for wrong in [wrongTeam, try f.app(4), try Fixture().app(3)] {
        try reject("untrusted successor") { try wrong.requireSuccessor(of: current, release: offer.release) }
    }
    let root = temp.appendingPathComponent("inventory/Hex Metal.app", isDirectory: true)
    let fixtureFiles = [
        "Contents/MacOS/blood-hex", "Contents/MacOS/hex-library", "Contents/MacOS/hex-rust-view",
        "Contents/MacOS/hex-update", "Contents/MacOS/libHexCohereMetal.dylib", "Contents/Frameworks/libhex_dsp.dylib"
    ]
    try require(Set(fixtureFiles) == Channel.binaries, "incomplete code inventory")
    for path in fixtureFiles {
        let file = root.appendingPathComponent(path)
        try fm.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data([0xcf, 0xfa, 0xed, 0xfe, 12, 0, 0, 1]).write(to: file)
        try require(chmod(file.path, 0o755) == 0, "fixture mode")
    }
    try verifyInventory(root)
    for name in ["hex-update", "hex-library", "hex-rust-view"] {
        let relative = "Contents/MacOS/" + name
        try require(Channel.nested[relative] == name, "helper identifier")
        let url = root.appendingPathComponent(relative)
        let outside = temp.appendingPathComponent("missing")
        try fm.moveItem(at: url, to: outside)
        try reject("missing helper") { try verifyInventory(root) }
        try fm.moveItem(at: outside, to: url)
        try require(chmod(url.path, 0o644) == 0, "fixture permissions")
        try reject("non-executable helper") { try verifyInventory(root) }
        try require(chmod(url.path, 0o755) == 0, "restore fixture mode")
    }
    let extra = root.appendingPathComponent("Contents/MacOS/other")
    try Data().write(to: extra)
    try reject("unexpected nested code") { try verifyInventory(root) }
    try fm.removeItem(at: extra)
    let plist = try PropertyListSerialization.data(fromPropertyList: f.plist(2), format: .xml, options: 0)
    try plist.write(to: root.appendingPathComponent("Contents/Info.plist"))
    try reject("unstapled build") { _ = try verifyBundle(root) }
    try Data("dummy ticket".utf8).write(to: root.appendingPathComponent("Contents/CodeResources"))
    try reject("unsigned code with forged metadata") { _ = try verifyBundle(root) }
}

// The real install path runs only on marker directories under the private
// fixture root. Both the transport and Apple trust boundary are substituted.
private func integration(_ f: Fixture, in temp: URL) throws {
    let fm = FileManager.default
    let profile = temp.appendingPathComponent("profile", isDirectory: true)
    try fm.createDirectory(at: profile, withIntermediateDirectories: false)
    let root = temp.appendingPathComponent(Channel.app, isDirectory: true)
    let marker = "Contents/Resources/marker"
    let live = root.appendingPathComponent(marker)
    try fm.createDirectory(at: live.deletingLastPathComponent(), withIntermediateDirectories: true)
    try Data("installed".utf8).write(to: live)
    let current = try f.app(2)
    let replacement = try f.app(3)
    let offer = try f.offer()
    var feed = offer.envelope
    var zip = f.zip
    var requests = [URL]()
    var events = [String]()
    var rejectPromoted = false
    func fetch(_ url: URL, _ limit: Int) throws -> Data {
        requests.append(url)
        if url == Channel.feed {
            try require(limit == 2048, "unbounded feed")
            return feed
        }
        try require(url == offer.release.asset && limit == f.zip.count, "unbound asset request")
        return zip
    }
    func verify(_ url: URL) throws -> VerifiedApp {
        try auditTree(url)
        let text = try String(contentsOf: url.appendingPathComponent(marker), encoding: .utf8)
        if text == "installed" { return current }
        guard text == "replacement", !rejectPromoted || url.path != root.path else { throw UpdateError.identity }
        return replacement
    }
    func run(_ command: Command, _ read: () throws -> Data = { Data() }) throws {
        events = []
        requests = []
        try runUpdate(command, root: root, installed: current, profile: profile, fetch: fetch,
                      verify: verify, emit: { events.append($0) }, input: read)
    }
    func stages() throws -> [URL] {
        try fm.contentsOfDirectory(at: temp, includingPropertiesForKeys: nil)
            .filter { $0.lastPathComponent.hasPrefix(".hex-metal-update-") }
    }
    func unchanged() throws {
        try require(try verify(root) == current, "live bundle changed on failure")
        try require(try stages().isEmpty, "stage leaked")
        try require(!events.contains(where: { $0.hasPrefix("APPLIED") }), "false success")
    }

    try run(.probe)
    try require(events == ["ELIGIBLE"] && requests.isEmpty, "probe accessed transport")
    feed = try f.offer(2).envelope
    try run(.check)
    try require(events == ["UP_TO_DATE"] && requests == [Channel.feed], "current build check")
    feed = offer.envelope
    try run(.check)
    try require(events == ["AVAILABLE\t4.0.0-beta.16.3\t\(offer.token)"] && requests == [Channel.feed], "offer")
    let stage = Command.stage(offer.token)
    try reject("wrong token") { try run(.stage(String(repeating: "0", count: 64))) }
    try require(requests == [Channel.feed], "fetched unconfirmed asset")
    feed = try f.offer(2).envelope
    try reject("persisted high-water rollback") { try run(.check) }
    feed = offer.envelope
    zip[0] ^= 1
    try reject("tampered ZIP") { try run(stage) }
    try unchanged()
    zip = f.zip
    for command in ["", "APPLY", " APPLY\n", "APPLY\nx", "APPLY\r\n"] {
        try run(stage) { Data(command.utf8) }
        try require(events == ["STAGED\t4.0.0-beta.16.3"], "unexpected cancellation")
        try unchanged()
    }
    let apply = Data("APPLY\n".utf8)
    try reject("changed candidate after staging") {
        try run(stage) {
            guard let pending = try stages().first else { throw Failure(message: "missing stage") }
            try Data("changed".utf8).write(to: pending.appendingPathComponent(Member().name))
            return apply
        }
    }
    try unchanged()
    rejectPromoted = true
    try reject("post-swap validation") { try run(stage) { apply } }
    try unchanged()
    rejectPromoted = false
    try run(stage) { apply }
    try require(events == ["STAGED\t4.0.0-beta.16.3", "APPLIED\t4.0.0-beta.16.3"], "apply protocol")
    try require(try verify(root) == replacement, "swap did not install")
    try require(try stages().isEmpty, "successful stage leaked")

    try Data("installed".utf8).write(to: live)
    feed = try f.offer(4).envelope
    try reject("new offer substituted at stage") { try run(stage) }
    try require(requests == [Channel.feed], "downloaded changed offer")
    try unchanged()
    let record = profile.appendingPathComponent("blood-beta-updates/highest.update")
    try Data("damaged".utf8).write(to: record)
    try reject("damaged high-water record") { try run(.check) }
    try fm.removeItem(at: record)
    try fm.createSymbolicLink(at: record, withDestinationURL: live)
    try reject("linked high-water record") { try run(.check) }
    try fm.removeItem(at: record)
    try unchanged()

    // Simulate a real exchange followed by a failed rollback. Keep the
    // original marker accessible in the stage for manual recovery.
    let store = try UpdateStore(profile: profile)
    _ = try store.check(offer.envelope, installed: current.distribution, expected: nil)
    rejectPromoted = true
    var calls = 0
    do {
        _ = try install(offer, at: root, current: current, store: store, fetch: fetch, verify: verify,
                        awaitApply: { true }, swap: { a, b in
            calls += 1
            if calls == 2 { throw UpdateError.storage }
            try swapBundles(a, b)
        })
        throw Failure(message: "rollback failure accepted")
    } catch UpdateError.rollback {}
    guard let backup = try stages().first, calls == 2 else { throw Failure(message: "lost backup") }
    try require(try verify(backup.appendingPathComponent(Channel.app)) == current, "backup changed")
}

@main
enum UpdateFixtures {
    static func main() {
        do { try run() }
        catch {
            let message = (error as? Failure)?.message ?? (error as? UpdateError)?.rawValue ?? "fixture I/O"
            print("failed: " + message)
            exit(1)
        }
    }

    private static func run() throws {
        umask(0o077)
        let fm = FileManager.default
        let root = fm.temporaryDirectory.resolvingSymlinksInPath().appendingPathComponent(UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: root) }
        let f = Fixture()
        if Array(CommandLine.arguments.dropFirst()) == ["--wire-fixture"] {
            // Only the public key and a synthetic signed message cross the pipe.
            let wire = try f.signed(f.json())
            _ = try Offer(wire, key: f.key)
            try FileHandle.standardOutput.write(contentsOf: Data((f.key + "\n").utf8) + wire)
            return
        }
        try contract(f)
        try identities(f, in: root)
        try archiveTests(in: root)
        try integration(f, in: root)
        print("ok: offline Blood beta updater fixtures")
    }
}
#endif
