import CryptoKit
import Darwin
import Foundation
import Security

// A dedicated, non-Apple release identity. Never accept this mode as a
// replacement for a Developer ID installation, or vice versa. Check the
// certificate DER digest in addition to the platform requirement selector.
enum BloodSigner {
    static let mode = "hex-metal-v1"
    static let certificate = "ef04b5f3b57b62c77015a12532023e0dd7a4c5ff4f8c3a4e0bf593ce0589d11e"
    static let selector = "a1f850593d64819e04a2dd8415700c94400e38f4"
    static let key = "165665129adee4a4b5ee59eaf4dd53747c0a48374c23151e4826aba0897b24cf"
}

struct Distribution: Equatable {
    let community: Bool
    let build: UInt64
    let version: String
    let source: String
    let tree: String
    let key: String

    init(plist: [String: Any]) throws {
        guard plist["CFBundleIdentifier"] as? String == Channel.id,
              plist["CFBundleName"] as? String == "Hex Metal", plist["CFBundleDisplayName"] as? String == "Hex Metal",
              plist["LSEnvironment"] == nil,
              plist["CFBundlePackageType"] as? String == "APPL",
              plist["CFBundleExecutable"] as? String == "blood-hex",
              plist["HexMetalChannel"] as? String == Channel.name,
              let sequence = plist["CFBundleVersion"] as? String,
              let number = UInt64(sequence), (1...2_147_483_647).contains(number), String(number) == sequence,
              let label = plist["CFBundleShortVersionString"] as? String,
              let commit = plist["HexMetalSource"] as? String, revision(commit),
              let treeID = plist["HexMetalTree"] as? String, revision(treeID),
              let publicKey = plist["HexMetalUpdateKey"] as? String
        else { throw UpdateError.ineligible }
        community = plist["HexMetalSigner"] != nil
        if community {
            guard plist["HexMetalSigner"] as? String == BloodSigner.mode,
                  publicKey == BloodSigner.key, number >= 4 else { throw UpdateError.ineligible }
        }
        _ = try versionParts(label)
        _ = try updateKey(publicKey)
        build = number
        version = label
        source = commit
        tree = treeID
        key = publicKey
    }

    func matches(_ release: Release) -> Bool {
        build == release.build && version == release.version && source == release.source && tree == release.tree
    }
}

struct VerifiedApp: Equatable {
    let distribution: Distribution
    let team: String
    let codeHash: Data

    func requireSuccessor(of current: VerifiedApp, release: Release) throws {
        guard team == current.team, distribution.key == current.distribution.key,
              distribution.community == current.distribution.community,
              distribution.build > current.distribution.build, distribution.matches(release)
        else { throw UpdateError.identity }
    }
}

func fileInfo(_ url: URL) throws -> stat {
    var info = stat()
    guard lstat(url.path, &info) == 0 else { throw UpdateError.storage }
    return info
}

func plainFile(_ url: URL, limit: Int64) throws {
    let info = try fileInfo(url)
    guard info.st_mode & S_IFMT == S_IFREG, info.st_nlink == 1, (1...limit).contains(info.st_size)
    else { throw UpdateError.identity }
}

func auditTree(_ root: URL) throws {
    let fm = FileManager.default
    var count = 0
    var bytes: Int64 = 0
    func visit(_ url: URL, depth: Int) throws {
        count += 1
        guard count <= 8192, depth <= 24 else { throw UpdateError.identity }
        let info = try fileInfo(url)
        switch info.st_mode & S_IFMT {
        case S_IFDIR:
            for child in try fm.contentsOfDirectory(at: url, includingPropertiesForKeys: nil) {
                try visit(child, depth: depth + 1)
            }
        case S_IFREG:
            guard info.st_nlink == 1, info.st_size >= 0, info.st_size <= 1_073_741_824 - bytes,
                  info.st_mode & 0o6000 == 0 else { throw UpdateError.identity }
            bytes += info.st_size
        default:
            throw UpdateError.identity
        }
    }
    try visit(root, depth: 0)
}

private func signingInfo(_ code: SecStaticCode) throws -> NSDictionary {
    var details: CFDictionary?
    let flags = SecCSFlags(rawValue: kSecCSSigningInformation)
    guard SecCodeCopySigningInformation(code, flags, &details) == errSecSuccess, let details
    else { throw UpdateError.identity }
    return details as NSDictionary
}

private func requirement(_ id: String, team: String? = nil, notarized: Bool = false) throws -> SecRequirement {
    var text = "anchor apple generic and identifier \"\(id)\""
    text += " and certificate 1[field.1.2.840.113635.100.6.2.6] exists"
    text += " and certificate leaf[field.1.2.840.113635.100.6.1.13] exists"
    if team == BloodSigner.certificate {
        text = "identifier \"\(id)\" and certificate leaf = H\"\(BloodSigner.selector)\""
    } else if let team {
        guard team.utf8.count == 10,
              team.utf8.allSatisfy({ (65...90).contains($0) || (48...57).contains($0) })
        else { throw UpdateError.identity }
        text += " and certificate leaf[subject.OU] = \"\(team)\""
    }
    if notarized && team != BloodSigner.certificate { text += " and notarized" }
    var req: SecRequirement?
    guard SecRequirementCreateWithString(text as CFString, [], &req) == errSecSuccess, let req
    else { throw UpdateError.identity }
    return req
}

// kSecCSNoNetworkAccess. The installed app and download must each carry a
// stapled ticket. Never fetch trust material as a side effect of probing.
private let offline = SecCSFlags(rawValue: 1 << 29)

private func verifyCode(at url: URL, id: String, team: String?, app: Bool) throws -> NSDictionary {
    var object: SecStaticCode?
    let req = try requirement(id, team: team, notarized: app)
    let flags = SecCSFlags(rawValue: kSecCSCheckAllArchitectures | kSecCSCheckNestedCode |
                            kSecCSStrictValidate | kSecCSRestrictSymlinks).union(offline)
    guard SecStaticCodeCreateWithPath(url as CFURL, [], &object) == errSecSuccess, let object,
          SecStaticCodeCheckValidity(object, flags, req) == errSecSuccess else { throw UpdateError.identity }
    let info = try signingInfo(object)
    if team == BloodSigner.certificate {
        guard let chain = info[kSecCodeInfoCertificates] as? [SecCertificate], chain.count == 1,
              hex(SHA256.hash(data: SecCertificateCopyData(chain[0]) as Data)) == BloodSigner.certificate
        else { throw UpdateError.identity }
    } else {
        guard info[kSecCodeInfoTimestamp] is Date else { throw UpdateError.identity }
    }
    guard let bits = info[kSecCodeInfoFlags] as? NSNumber,
          bits.uint32Value & 0x10000 != 0 // kSecCodeSignatureRuntime
    else { throw UpdateError.identity }
    return info
}

private func requireARM64(_ url: URL) throws {
    let f = try FileHandle(forReadingFrom: url)
    defer { try? f.close() }
    // MH_MAGIC_64, CPU_TYPE_ARM64. Distribution binaries are thin.
    guard try f.read(upToCount: 8) == Data([0xcf, 0xfa, 0xed, 0xfe, 12, 0, 0, 1])
    else { throw UpdateError.identity }
}

func verifyInventory(_ root: URL) throws {
    var found = Set<String>()
    for directory in ["Contents/MacOS", "Contents/Frameworks"] {
        let path = root.appendingPathComponent(directory)
        let items = try FileManager.default.contentsOfDirectory(atPath: path.path)
        for item in items { found.insert(directory + "/" + item) }
    }
    guard found == Channel.binaries else { throw UpdateError.identity }
    for file in found {
        let url = root.appendingPathComponent(file)
        let info = try fileInfo(url)
        guard info.st_mode & S_IFMT == S_IFREG, info.st_nlink == 1,
              info.st_mode & 0o7777 == 0o755, access(url.path, X_OK) == 0
        else { throw UpdateError.identity }
        try requireARM64(url)
    }
}

func verifyBundle(_ root: URL) throws -> VerifiedApp {
    guard root.lastPathComponent == Channel.app, root.path == root.resolvingSymlinksInPath().path,
          !root.path.contains("/AppTranslocation/"), !root.path.hasPrefix("/System/")
    else { throw UpdateError.ineligible }
    try auditTree(root)
    let infoURL = root.appendingPathComponent("Contents/Info.plist")
    try plainFile(infoURL, limit: 1_048_576)
    guard let plist = try PropertyListSerialization.propertyList(from: Data(contentsOf: infoURL),
                                                               format: nil) as? [String: Any]
    else { throw UpdateError.ineligible }
    let distribution = try Distribution(plist: plist)
    if !distribution.community {
        try plainFile(root.appendingPathComponent("Contents/CodeResources"), limit: 4_194_304)
    } else {
        let pin = root.appendingPathComponent("Contents/Resources/blood-beta.pub")
        try plainFile(pin, limit: 65)
        guard try Data(contentsOf: pin) == Data((BloodSigner.key + "\n").utf8) else { throw UpdateError.identity }
    }
    let main = root.appendingPathComponent(Channel.main)
    try verifyInventory(root)
    let pinned = distribution.community ? BloodSigner.certificate : nil
    let info = try verifyCode(at: root, id: Channel.id, team: pinned, app: true)
    guard let team = pinned ?? (info[kSecCodeInfoTeamIdentifier] as? String),
          distribution.community || team != BloodSigner.certificate,
          let hash = info[kSecCodeInfoUnique] as? Data,
          let executable = info[kSecCodeInfoMainExecutable] as? URL, executable.path == main.path
    else { throw UpdateError.identity }

    for (file, suffix) in Channel.nested {
        let binary = root.appendingPathComponent(file)
        _ = try verifyCode(at: binary, id: "\(Channel.id).\(suffix)", team: team, app: false)
    }
    return VerifiedApp(distribution: distribution, team: team, codeHash: hash)
}

// Derive the only replaceable target from the running helper, then bind it to
// the live GUI's verified executable. A shell cannot drive the APPLY protocol.
func runningInstallation() throws -> (URL, VerifiedApp) {
    var me: SecCode?
    var meStatic: SecStaticCode?
    guard SecCodeCopySelf([], &me) == errSecSuccess, let me,
          SecCodeCopyStaticCode(me, [], &meStatic) == errSecSuccess, let meStatic,
          let executable = try signingInfo(meStatic)[kSecCodeInfoMainExecutable] as? URL
    else { throw UpdateError.ineligible }
    let root = executable.deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    guard root.appendingPathComponent(Channel.helper).path == executable.path,
          access(root.path, W_OK) == 0, access(root.deletingLastPathComponent().path, W_OK) == 0
    else { throw UpdateError.ineligible }
    let installed = try verifyBundle(root)
    let helperReq = try requirement(Channel.id + ".hex-update", team: installed.team)
    let parentReq = try requirement(Channel.id, team: installed.team)
    var parent: SecCode?
    var parentStatic: SecStaticCode?
    let attrs = [kSecGuestAttributePid as String: NSNumber(value: getppid())] as CFDictionary
    guard SecCodeCheckValidity(me, offline, helperReq) == errSecSuccess,
          SecCodeCopyGuestWithAttributes(nil, attrs, [], &parent) == errSecSuccess, let parent,
          SecCodeCheckValidity(parent, offline, parentReq) == errSecSuccess,
          SecCodeCopyStaticCode(parent, [], &parentStatic) == errSecSuccess, let parentStatic
    else { throw UpdateError.ineligible }
    let info = try signingInfo(parentStatic)
    guard let main = info[kSecCodeInfoMainExecutable] as? URL,
          main.path == root.appendingPathComponent(Channel.main).path,
          info[kSecCodeInfoUnique] as? Data == installed.codeHash
    else { throw UpdateError.ineligible }
    return (root, installed)
}
