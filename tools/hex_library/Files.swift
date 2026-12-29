import CryptoKit
import Darwin
import Foundation

enum Failure: Error {
    case usage, unsafe, invalid, busy, io, database, verification
}

func require(_ condition: Bool, _ error: Failure = .invalid) throws {
    if !condition { throw error }
}

func digest(_ text: String) -> String {
    Data(SHA256.hash(data: Data(text.utf8))).base64EncodedString()
}

func json<Value: Encodable>(_ value: Value) throws -> String {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
    return String(decoding: try encoder.encode(value), as: UTF8.self)
}

struct FileStamp: Equatable {
    let identity: String
    let size: Int64
    let revision: String
    let permissions: mode_t

    init(_ s: stat, directory: Bool, strict: Bool, ancestor: Bool = false) throws {
        let type = s.st_mode & S_IFMT
        try require(type == (directory ? S_IFDIR : S_IFREG), .unsafe)
        try require(directory || s.st_nlink == 1, .unsafe)
        permissions = s.st_mode & 0o7777
        if ancestor {
            // System parents such as /Users, or sticky /private/tmp, may be shared.
            try require(s.st_uid == geteuid() || s.st_uid == 0, .unsafe)
            try require(permissions & 0o002 == 0 || permissions & 0o1000 != 0, .unsafe)
        } else {
            try require(s.st_uid == geteuid() && permissions & 0o022 == 0, .unsafe)
            if strict {
                try require(permissions == (directory ? 0o700 : 0o600), .unsafe)
            }
        }
        identity = "\(s.st_dev):\(s.st_ino)"
        size = s.st_size
        let m = s.st_mtimespec
        let c = s.st_ctimespec
        revision = "\(identity):\(size):\(m.tv_sec):\(m.tv_nsec):\(c.tv_sec):\(c.tv_nsec)"
    }
}

final class Descriptor {
    let fd: Int32

    init(_ value: Int32) throws {
        guard value >= 0 else { throw Failure.io }
        fd = value
    }

    deinit { _ = Darwin.close(fd) }

    func stamp(directory: Bool = false, strict: Bool = false, ancestor: Bool = false) throws -> FileStamp {
        var s = stat()
        try require(fstat(fd, &s) == 0, .io)
        return try FileStamp(s, directory: directory, strict: strict, ancestor: ancestor)
    }

    func readBlock(_ count: Int) throws -> Data {
        var block = Data(count: count)
        var offset = 0
        try block.withUnsafeMutableBytes { (raw: UnsafeMutableRawBufferPointer) in
            guard let bytes = raw.baseAddress else { return }
            while offset < count {
                let n = Darwin.read(fd, bytes.advanced(by: offset), count - offset)
                if n < 0 && errno == EINTR { continue }
                try require(n > 0, .io)
                offset += n
            }
        }
        return block
    }

    func write(_ block: Data) throws {
        try block.withUnsafeBytes { (raw: UnsafeRawBufferPointer) in
            guard let bytes = raw.baseAddress else { return }
            var offset = 0
            while offset < raw.count {
                let n = Darwin.write(fd, bytes.advanced(by: offset), raw.count - offset)
                if n < 0 && errno == EINTR { continue }
                try require(n > 0, .io)
                offset += n
            }
        }
    }
}

// All user-supplied directory components are traversed with pinned descriptors.
// SQLite needs a path, so it also gets SQLITE_OPEN_NOFOLLOW and name checks.
struct Directory {
    let path: String
    let handle: Descriptor
    let lineage: Set<String>
    let identity: String
    var fd: Int32 { handle.fd }

    static func checkLeaf(_ leaf: String) throws {
        try require(!leaf.isEmpty && leaf != "." && leaf != ".." &&
                    !leaf.contains("/") && !leaf.utf8.contains(0), .unsafe)
    }

    init(_ path: String, strict: Bool = false) throws {
        try require(path.hasPrefix("/") && path.utf8.count < Int(PATH_MAX) - 64, .unsafe)
        let components = path.dropFirst().split(separator: "/", omittingEmptySubsequences: false)
        var directory = try Descriptor(Darwin.open("/", O_RDONLY | O_CLOEXEC | O_DIRECTORY))
        var ancestors = Set<String>()
        for (i, component) in components.enumerated() {
            let name = String(component)
            try Self.checkLeaf(name)
            let flags = O_RDONLY | O_CLOEXEC | O_DIRECTORY | O_NOFOLLOW | O_NONBLOCK
            directory = try Descriptor(openat(directory.fd, name, flags))
            let ancestor = i < components.count - 1
            let info = try directory.stamp(directory: true, strict: strict, ancestor: ancestor)
            ancestors.insert(info.identity)
        }
        self.path = path
        handle = directory
        lineage = ancestors
        identity = try directory.stamp(directory: true, strict: strict).identity
    }

    func validate() throws {
        let check = try Directory(path)
        try require(identity == check.identity, .unsafe)
    }

    func entry(_ name: String, directory: Bool = false, strict: Bool = false) throws -> FileStamp? {
        try Self.checkLeaf(name)
        var s = stat()
        if fstatat(fd, name, &s, AT_SYMLINK_NOFOLLOW) != 0 {
            if errno == ENOENT { return nil }
            throw Failure.io
        }
        return try FileStamp(s, directory: directory, strict: strict)
    }

    func child(_ name: String, strict: Bool = false, create: Bool = false) throws -> Directory? {
        if try entry(name, directory: true, strict: strict) == nil {
            guard create else { return nil }
            try require(mkdirat(fd, name, 0o700) == 0, .io)
        }
        let child = try Directory(path + "/" + name, strict: strict)
        try require(child.lineage.contains(identity), .unsafe)
        return child
    }

    func read(_ name: String, limit: Int64, strict: Bool = false) throws -> Data {
        guard let initial = try entry(name, strict: strict) else { throw Failure.io }
        try require(initial.size > 0 && initial.size <= limit)
        let file = try openFile(name)
        try require(try file.stamp() == initial, .busy)
        let bytes = try file.readBlock(Int(initial.size))
        try require(try file.stamp() == initial && entry(name) == initial, .busy)
        return bytes
    }

    func openFile(_ name: String) throws -> Descriptor {
        try Self.checkLeaf(name)
        let flags = O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW
        let file = try Descriptor(openat(fd, name, flags))
        _ = try file.stamp()
        return file
    }

    func exclusiveFile(_ name: String) throws -> Descriptor {
        try Self.checkLeaf(name)
        let flags = O_RDWR | O_CLOEXEC | O_NOFOLLOW | O_EXCL | O_CREAT
        let file = try Descriptor(openat(fd, name, flags, 0o600))
        _ = try file.stamp(strict: true)
        return file
    }

    func lock() throws -> Descriptor {
        let name = ".hex-library.lock"
        let flags = O_RDWR | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK | O_CREAT
        let file = try Descriptor(openat(fd, name, flags, 0o600))
        let info = try file.stamp(strict: true)
        try require(flock(file.fd, LOCK_EX | LOCK_NB) == 0, .busy)
        try require(try entry(name, strict: true) == info, .unsafe)
        return file
    }
}
