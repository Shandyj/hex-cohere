#if UPDATE_FIXTURES
import Darwin
import Foundation
import zlib

private extension Data {
    mutating func word(_ n: Int) {
        append(UInt8(truncatingIfNeeded: n))
        append(UInt8(truncatingIfNeeded: n >> 8))
    }

    mutating func dword(_ n: Int) {
        word(n)
        word(n >> 16)
    }
}

// Tiny ZIP32 fixtures built entirely in memory. Method 8 uses a single raw
// DEFLATE stored block, optionally with ditto-style trailing descriptors.
struct Member {
    var name = "Hex Metal.app/Contents/Resources/marker"
    var content = "replacement"
    var mode = 0o100644
    var method = 8
    var descriptor = true
    var localName: String?
}

func makeArchive(_ members: [Member] = [Member()]) -> Data {
    var body = Data()
    var directory = Data()
    for item in members {
        let offset = body.count
        let bytes = Data(item.content.utf8)
        let crc = bytes.withUnsafeBytes { raw in
            Int(crc32(0, raw.bindMemory(to: UInt8.self).baseAddress, uInt(bytes.count)))
        }
        var payload = Data()
        if item.method == 8 {
            payload.append(1)
            payload.word(bytes.count)
            payload.word(~bytes.count)
        }
        payload.append(bytes)
        let name = Data(item.name.utf8)
        let localName = Data((item.localName ?? item.name).utf8)
        let flags = item.descriptor ? 8 : 0
        body.dword(0x04034b50)
        for n in [20, flags, item.method, 0, 0] { body.word(n) }
        for n in [crc, payload.count, bytes.count] { body.dword(item.descriptor ? 0 : n) }
        body.word(localName.count)
        body.word(0)
        body.append(localName)
        body.append(payload)
        if item.descriptor {
            for n in [0x08074b50, crc, payload.count, bytes.count] { body.dword(n) }
        }
        directory.dword(0x02014b50)
        for n in [0x0314, 20, flags, item.method, 0, 0] { directory.word(n) }
        for n in [crc, payload.count, bytes.count] { directory.dword(n) }
        for n in [name.count, 0, 0, 0, 0] { directory.word(n) }
        directory.dword(item.mode << 16)
        directory.dword(offset)
        directory.append(name)
    }
    let start = body.count
    body.append(directory)
    body.dword(0x06054b50)
    for n in [0, 0, members.count, members.count] { body.word(n) }
    body.dword(directory.count)
    body.dword(start)
    body.word(0)
    return body
}

func archiveTests(in temp: URL) throws {
    let fm = FileManager.default
    let target = temp.appendingPathComponent("unpack", isDirectory: true)
    try fm.createDirectory(at: target, withIntermediateDirectories: false)
    defer { try? fm.removeItem(at: target) }
    let badNames = [
        "Other.app/exe", "Hex Metal.app/../escaped", "Hex Metal.app/Contents//marker",
        "Hex Metal.app/./marker", "Hex Metal.app/../", "Hex Metal.app/Contents\\marker",
        "Hex Metal.app/Contents:marker", "Hex Metal.app/\0bad", "Hex Metal.app/\nbad",
        target.appendingPathComponent("absolute").path, "__MACOSX/Hex Metal.app/resource"
    ]
    for name in badNames {
        try reject("unsafe member") { try unpack(makeArchive([Member(name: name)]), into: target) }
    }
    for members in [
        [Member(mode: 0o120777)], [Member(mode: 0o010600)], [Member(mode: 0o104755)],
        [Member(localName: "Hex Metal.app/Contents/Resources/MARKER")],
        [Member(), Member()], [Member(), Member(name: "Hex Metal.app/contents/Resources/other")],
        [Member(method: 99)], [Member(name: "Hex Metal.app/", mode: 0o040755)]
    ] {
        try reject("invalid member type, duplicate or inconsistent header") {
            try unpack(makeArchive(members), into: target)
        }
    }
    var damaged = makeArchive()
    damaged[30 + Member().name.utf8.count + 5] ^= 1
    try reject("CRC failure") { try unpack(damaged, into: target) }
    try fm.removeItem(at: target)
    try fm.createDirectory(at: target, withIntermediateDirectories: false)
    for n in [0, 21, 22, 50, damaged.count - 1] {
        try reject("truncated archive") { try unpack(damaged.prefix(n), into: target) }
    }
    let app = target.appendingPathComponent(Channel.app)
    let sentinel = temp.appendingPathComponent("sentinel")
    try Data("safe".utf8).write(to: sentinel)
    try fm.createSymbolicLink(at: app, withDestinationURL: sentinel)
    try reject("existing link") { try unpack(makeArchive(), into: target) }
    try reject("symlink audit") { try auditTree(target) }
    try fm.removeItem(at: app)
    try fm.linkItem(at: sentinel, to: app)
    try reject("hardlink audit") { try auditTree(target) }
    try fm.removeItem(at: app)
    try require(try Data(contentsOf: sentinel) == Data("safe".utf8), "sentinel changed")
    try require(!fm.fileExists(atPath: temp.appendingPathComponent("escaped").path), "path escaped")
    let members = [
        Member(name: "Hex Metal.app/", content: "", mode: 0o040755, method: 0, descriptor: false),
        Member(name: "Hex Metal.app/Contents/MacOS/hex-library", content: "fake", mode: 0o100755, method: 0, descriptor: false),
        Member()
    ]
    try unpack(makeArchive(members), into: target)
    try auditTree(app)
    let marker = target.appendingPathComponent(Member().name)
    try require(try String(contentsOf: marker, encoding: .utf8) == "replacement", "deflate failed")
    let helper = target.appendingPathComponent(members[1].name)
    try require(try fileInfo(helper).st_mode & 0o777 == 0o755, "helper mode")
    try reject("unsigned fixture") { _ = try verifyBundle(app) }
}
#endif
