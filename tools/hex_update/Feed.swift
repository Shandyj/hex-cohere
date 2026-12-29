// The public channel is pinned here. No endpoint, path, key or team comes from CLI input.
import CryptoKit
import Foundation

enum UpdateError: String, Error {
    case ineligible = "Ineligible installation"
    case feed = "Invalid update feed"
    case signature = "Update signature failed"
    case stale = "Stale update"
    case changed = "Offer changed, check again"
    case archive = "Invalid update archive"
    case asset = "Update download mismatch"
    case network = "Download failed"
    case identity = "App verification failed"
    case storage = "Update storage unavailable"
    case rollback = "Recovery required, backup kept"
}

enum Channel {
    static let name = "blood-beta"
    static let format = "com.shandyj.hex-metal.blood.arm64.v1"
    static let app = "Hex Metal.app"
    static let id = "com.shandyj.hex-metal.blood"
    static let helper = "Contents/MacOS/hex-update"
    static let main = "Contents/MacOS/blood-hex"
    static let nested = [
        helper: "hex-update",
        "Contents/MacOS/hex-library": "hex-library",
        "Contents/MacOS/hex-rust-view": "hex-rust-view",
        "Contents/MacOS/libHexCohereMetal.dylib": "cohere-metal",
        "Contents/Frameworks/libhex_dsp.dylib": "dsp"
    ]
    static let binaries = Set(nested.keys).union([main])
    static let feed = URL(string: "https://raw.githubusercontent.com/Shandyj/hex-cohere/blood-beta-feed/Hex-Metal-arm64.update")!
    static let releases = "https://github.com/Shandyj/hex-cohere/releases/download"
    static let maxEnvelope = 2048
    static let maxZip = 512 * 1024 * 1024
}

func hex<S: Sequence>(_ bytes: S) -> String where S.Element == UInt8 {
    bytes.map { String(format: "%02x", $0) }.joined()
}

func lowerHex(_ value: String, count: Int) -> Bool {
    value.utf8.count == count && value.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
}

private func decodeHex(_ string: String, count: Int) throws -> Data {
    guard lowerHex(string, count: count * 2) else { throw UpdateError.signature }
    var result = Data()
    var remaining = string[...]
    while !remaining.isEmpty {
        guard let byte = UInt8(remaining.prefix(2), radix: 16) else { throw UpdateError.signature }
        result.append(byte)
        remaining = remaining.dropFirst(2)
    }
    return result
}

func updateKey(_ value: String) throws -> Curve25519.Signing.PublicKey {
    let bytes = try decodeHex(value, count: 32)
    guard bytes.contains(where: { $0 != 0 }) else { throw UpdateError.signature }
    return try Curve25519.Signing.PublicKey(rawRepresentation: bytes)
}

func revision(_ value: String) -> Bool {
    lowerHex(value, count: 40) && value.contains(where: { $0 != "0" })
}

// Match the decimal field limits in the separate publisher.
func versionParts(_ version: String) throws -> [UInt64] {
    let halves = version.components(separatedBy: "-beta.")
    guard halves.count == 2, version.utf8.count <= 128 else { throw UpdateError.feed }
    let base = halves[0].components(separatedBy: ".")
    let beta = halves[1].components(separatedBy: ".")
    guard base.count == 3, beta.count == 2 else { throw UpdateError.feed }
    return try (base + beta).map {
        guard let n = UInt64($0), n <= 999_999_999, String(n) == $0 else { throw UpdateError.feed }
        return n
    }
}

struct Release: Decodable, Equatable {
    let format: String
    let channel: String
    let build: UInt64
    let tag: String
    let version: String
    let source: String
    let tree: String
    let size: Int
    let sha256: String
    let dmg_sha256: String

    var asset: URL {
        URL(string: "\(Channel.releases)/\(tag)/Hex-Metal-\(version)-arm64.zip")!
    }

    fileprivate func validate(_ json: String) throws {
        _ = try versionParts(version)
        guard format == Channel.format, channel == Channel.name, (1...2_147_483_647).contains(build),
              revision(source), revision(tree),
              tag == "\(Channel.name)-\(build)-\(source.prefix(12))",
              (1...Channel.maxZip).contains(size), lowerHex(sha256, count: 64),
              lowerHex(dmg_sha256, count: 64), sha256 != dmg_sha256 else { throw UpdateError.feed }

        // With the constrained strings above no field contains escapes or commas.
        // Compare exact compact members, permitting any order but no duplicates,
        // extra keys, alternate numeric representations or hidden JSON payloads.
        let expected = [
            "\"format\":\"\(format)\"", "\"channel\":\"\(channel)\"", "\"build\":\(build)",
            "\"tag\":\"\(tag)\"", "\"version\":\"\(version)\"", "\"source\":\"\(source)\"",
            "\"tree\":\"\(tree)\"", "\"size\":\(size)", "\"sha256\":\"\(sha256)\"",
            "\"dmg_sha256\":\"\(dmg_sha256)\""
        ]
        guard json.hasPrefix("{"), json.hasSuffix("}\n"),
              json.dropFirst().dropLast(2).components(separatedBy: ",").sorted() == expected.sorted()
        else { throw UpdateError.feed }
    }

    func validateAsset(_ bytes: Data) throws {
        guard bytes.count == size, hex(SHA256.hash(data: bytes)) == sha256 else { throw UpdateError.asset }
    }
}

struct Offer {
    let envelope: Data
    let release: Release
    var token: String { hex(SHA256.hash(data: envelope)) }

    init(_ bytes: Data, key: String) throws {
        guard (131...Channel.maxEnvelope).contains(bytes.count),
              bytes.dropFirst(128).first == 10, bytes.last == 10,
              let signature = String(data: bytes.prefix(128), encoding: .ascii)
        else { throw UpdateError.feed }
        let payload = bytes.dropFirst(129)
        let signer = try updateKey(key)
        guard try signer.isValidSignature(decodeHex(signature, count: 64), for: payload)
        else { throw UpdateError.signature }
        guard let json = String(data: payload, encoding: .ascii),
              let decoded = try? JSONDecoder().decode(Release.self, from: payload)
        else { throw UpdateError.feed }
        try decoded.validate(json)
        envelope = bytes
        release = decoded
    }

    // Identical offers may be retried after interruption. A publisher cannot
    // reuse an observed build number or regress the version with a larger one.
    func isNewer(than installed: Distribution, previous: Offer?) throws -> Bool {
        if let prior = previous, prior.envelope != envelope {
            guard release.build > prior.release.build, release.source != prior.release.source,
                  release.tree != prior.release.tree, release.sha256 != prior.release.sha256,
                  release.dmg_sha256 != prior.release.dmg_sha256,
                  try versionParts(prior.release.version).lexicographicallyPrecedes(versionParts(release.version))
            else { throw UpdateError.stale }
        }
        if release.build == installed.build {
            guard installed.matches(release) else { throw UpdateError.stale }
            return false
        }
        guard release.build > installed.build, release.source != installed.source, release.tree != installed.tree,
              try versionParts(installed.version).lexicographicallyPrecedes(versionParts(release.version))
        else { throw UpdateError.stale }
        return true
    }
}
