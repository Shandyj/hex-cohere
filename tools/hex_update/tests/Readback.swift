#if UPDATE_READBACK
import Foundation

/// Exercise the production verifier, feed transport and archive reader without
/// starting the GUI or touching an installation. The working area is disposable.
@main
enum Readback {
    static func main() {
        do { try verify() }
        catch {
            print((error as? UpdateError)?.rawValue ?? "Release verification failed")
            exit(1)
        }
    }

    static func verify() throws {
        let args = CommandLine.arguments
        guard args.count == 3 else { throw UpdateError.ineligible }
        let installed = try verifyBundle(URL(fileURLWithPath: args[1], isDirectory: true))
        guard installed.distribution.community else { throw UpdateError.identity }
        let fm = FileManager.default
        let dir = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try fm.createDirectory(at: dir, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer { try? fm.removeItem(at: dir) }
        let data: Data
        if args[2] == "--github" {
            let meta = try download(Channel.feed, Channel.maxEnvelope)
            let offer = try Offer(meta, key: installed.distribution.key)
            guard installed.distribution.matches(offer.release),
                  try !offer.isNewer(than: installed.distribution, previous: nil) else { throw UpdateError.changed }
            data = try download(offer.release.asset, offer.release.size)
            try offer.release.validateAsset(data)
            print("Signed GitHub feed and ZIP digest verified")
        } else {
            data = try Data(contentsOf: URL(fileURLWithPath: args[2]), options: [.mappedIfSafe])
        }
        try unpack(data, into: dir)
        let root = dir.appendingPathComponent(Channel.app, isDirectory: true)
        guard try verifyBundle(root) == installed else { throw UpdateError.identity }
        print("Verified \(installed.distribution.version) with production archive and signature checks")
    }
}
#endif
