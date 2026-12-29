import Darwin
import Foundation

enum ViewError: Error {
    case usage, unsafe, changed, invalid, limit, io, database
}

func check(_ value: Bool, _ error: ViewError = .invalid) throws {
    if !value { throw error }
}

struct Identity: Hashable {
    let device: dev_t
    let inode: ino_t
}

// Deliberately omit atime. Verify both the descriptor and the directory entry
// after copying, and check the original stamps again just before publication.
struct Stamp: Equatable {
    let identity: Identity
    let size: Int64
    let modified: Int
    let modifiedNS: Int
    let changed: Int
    let changedNS: Int
    let flags: UInt32

    init(_ s: stat, directory: Bool, ancestor: Bool = false) throws {
        try check(s.st_mode & S_IFMT == (directory ? S_IFDIR : S_IFREG), .unsafe)
        try check(directory || s.st_nlink == 1, .unsafe)
        try check(s.st_flags & UInt32(SF_DATALESS) == 0, .unsafe)
        let mode = s.st_mode & 0o7777
        if ancestor {
            let sticky = s.st_uid == 0 && mode & 0o1000 != 0
            try check(s.st_uid == 0 || s.st_uid == geteuid(), .unsafe)
            try check(mode & 0o022 == 0 || sticky, .unsafe)
        } else {
            try check(s.st_uid == geteuid() && mode == (directory ? 0o700 : 0o600), .unsafe)
        }
        identity = Identity(device: s.st_dev, inode: s.st_ino)
        size = s.st_size
        modified = s.st_mtimespec.tv_sec
        modifiedNS = s.st_mtimespec.tv_nsec
        changed = s.st_ctimespec.tv_sec
        changedNS = s.st_ctimespec.tv_nsec
        flags = s.st_flags
    }
}

final class Descriptor {
    let fd: Int32

    init(_ fd: Int32) throws {
        guard fd >= 0 else { throw ViewError.io }
        self.fd = fd
    }

    deinit { _ = Darwin.close(fd) }

    // An extended allow ACE can bypass otherwise private POSIX mode bits.
    private func checkACL() throws {
        errno = 0
        guard let acl = acl_get_fd_np(fd, ACL_TYPE_EXTENDED) else {
            try check(errno == ENOENT || errno == 0, .unsafe)
            return
        }
        defer { _ = acl_free(UnsafeMutableRawPointer(acl)) }
        var entry: acl_entry_t?
        var index: Int32 = 0
        while acl_get_entry(acl, index, &entry) == 0 {
            var tag = ACL_UNDEFINED_TAG
            try check(acl_get_tag_type(entry, &tag) == 0 && tag == ACL_EXTENDED_DENY, .unsafe)
            index += 1
        }
        try check(errno == EINVAL, .unsafe)
    }

    func stamp(directory: Bool = false, ancestor: Bool = false) throws -> Stamp {
        var s = stat()
        try check(fstat(fd, &s) == 0, .io)
        let info = try Stamp(s, directory: directory, ancestor: ancestor)
        if directory {
            var fs = statfs()
            try check(fstatfs(fd, &fs) == 0 && fs.f_flags & UInt32(MNT_LOCAL) != 0, .unsafe)
        }
        if !ancestor { try checkACL() }
        return info
    }

    func read(_ count: Int, at offset: Int64 = 0) throws -> Data {
        var bytes = Data(count: count)
        try bytes.withUnsafeMutableBytes { (buffer: UnsafeMutableRawBufferPointer) in
            guard let base = buffer.baseAddress else { return }
            var pos = 0
            while pos < count {
                let n = pread(fd, base.advanced(by: pos), count - pos, offset + Int64(pos))
                if n < 0 && errno == EINTR { continue }
                try check(n > 0, .io)
                pos += n
            }
        }
        return bytes
    }

    func write(_ bytes: Data) throws {
        try bytes.withUnsafeBytes { (buffer: UnsafeRawBufferPointer) in
            guard let base = buffer.baseAddress else { return }
            var pos = 0
            while pos < buffer.count {
                let n = Darwin.write(fd, base.advanced(by: pos), buffer.count - pos)
                if n < 0 && errno == EINTR { continue }
                try check(n > 0, .io)
                pos += n
            }
        }
    }

    func blocks(size: Int64, _ body: (Data, Int64) throws -> Void) throws {
        var offset: Int64 = 0
        while offset < size {
            let block = try read(Int(min(size - offset, 256 * 1024)), at: offset)
            try body(block, offset)
            offset += Int64(block.count)
        }
    }
}

struct Directory {
    let path: String
    let handle: Descriptor
    let lineage: [Identity]
    let identity: Identity
    var fd: Int32 { handle.fd }

    static func leaf(_ name: String) throws {
        try check(!name.isEmpty && name != "." && name != ".." && !name.utf8.contains(47)
                  && !name.utf8.contains(0) && name.utf8.count <= 255, .unsafe)
    }

    init(_ path: String) throws {
        try check(path.hasPrefix("/") && path.utf8.count < Int(PATH_MAX) - 48, .unsafe)
        let parts = path.dropFirst().split(separator: "/", omittingEmptySubsequences: false)
        let flags = O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK
        var current = try Descriptor(Darwin.open("/", flags))
        var parents = [Identity]()
        for (i, part) in parts.enumerated() {
            let leaf = String(part)
            try Self.leaf(leaf)
            current = try Descriptor(openat(current.fd, leaf, flags))
            parents.append(try current.stamp(directory: true, ancestor: i + 1 < parts.count).identity)
        }
        guard let id = parents.last else { throw ViewError.unsafe }
        self.path = path
        handle = current
        lineage = parents
        identity = id
    }

    func validate() throws {
        try check(try Directory(path).lineage == lineage, .changed)
    }

    func names() throws -> Set<String> {
        try validate()
        return try Set(FileManager.default.contentsOfDirectory(atPath: path))
    }

    func entry(_ name: String, directory: Bool = false) throws -> Stamp? {
        try Self.leaf(name)
        var s = stat()
        if fstatat(fd, name, &s, AT_SYMLINK_NOFOLLOW) != 0 {
            if errno == ENOENT { return nil }
            throw ViewError.io
        }
        return try Stamp(s, directory: directory)
    }

    func child(_ name: String) throws -> Directory? {
        guard let info = try entry(name, directory: true) else { return nil }
        let result = try Directory(path + "/" + name)
        try check(result.lineage == lineage + [info.identity], .changed)
        return result
    }

    func create(_ name: String) throws -> Directory {
        try Self.leaf(name)
        try check(mkdirat(fd, name, 0o700) == 0, .io)
        do {
            guard let dir = try child(name) else { throw ViewError.changed }
            return dir
        } catch {
            _ = unlinkat(fd, name, AT_REMOVEDIR)
            throw error
        }
    }

    func open(_ name: String, expected: Stamp) throws -> Descriptor {
        try Self.leaf(name)
        let file = try Descriptor(openat(fd, name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK))
        try check(try file.stamp() == expected, .changed)
        return file
    }

    private func exclusive(_ name: String) throws -> Descriptor {
        try Self.leaf(name)
        let flags = O_RDWR | O_CLOEXEC | O_EXCL | O_NOFOLLOW | O_CREAT
        let output = try Descriptor(openat(fd, name, flags, 0o600))
        _ = try output.stamp()
        return output
    }

    @discardableResult
    func save(_ name: String, _ data: Data) throws -> Stamp {
        let file = try exclusive(name)
        try file.write(data)
        try check(fsync(file.fd) == 0, .io)
        let saved = try file.stamp()
        try check(try saved.size == data.count && file.read(data.count) == data && entry(name) == saved, .io)
        return saved
    }

    // fclonefileat pins the source inode. Copy just the data fork instead if
    // cloning would carry xattrs or special flags into the disposable view.
    @discardableResult
    func replicate(_ name: String, from source: Descriptor, stamp: Stamp) throws -> Stamp {
        try Self.leaf(name)
        try check(try source.stamp() == stamp, .changed)
        let plain = stamp.flags == 0 && flistxattr(source.fd, nil, 0, 0) == 0
        if !plain || fclonefileat(source.fd, fd, name, UInt32(CLONE_NOOWNERCOPY)) != 0 {
            if plain { try check([EXDEV, ENOTSUP, EOPNOTSUPP, ENOSYS, EINVAL].contains(errno), .io) }
            let output = try exclusive(name)
            try source.blocks(size: stamp.size) { data, _ in try output.write(data) }
            try check(fsync(output.fd) == 0, .io)
        }
        guard let copy = try entry(name) else { throw ViewError.io }
        try check(copy.size == stamp.size && copy.identity != stamp.identity, .unsafe)
        let output = try open(name, expected: copy)
        try source.blocks(size: stamp.size) { data, offset in
            try check(try output.read(data.count, at: offset) == data, .io)
        }
        try check(try source.stamp() == stamp && output.stamp() == copy && entry(name) == copy, .changed)
        return copy
    }
}
