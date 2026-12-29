// Read the small subset of ZIP32 produced for this channel. Never hand
// archive-controlled paths, links, permissions or extra fields to an unpacker.
import Darwin
import Foundation
import zlib

private struct Entry {
    let path: [String]
    let directory: Bool
    let compressed: Range<Int>
    let length: Int
    let method: Int
    let checksum: Int
}

private struct Zip {
    let bytes: UnsafeRawBufferPointer

    func u16(_ i: Int) -> Int {
        Int(bytes[i]) | Int(bytes[i + 1]) << 8
    }

    func u32(_ i: Int) -> Int {
        u16(i) | u16(i + 2) << 16
    }

    func entries() throws -> [Entry] {
        let end = bytes.count - 22
        guard end >= 0, u32(end) == 0x06054b50, u16(end + 20) == 0,
              u32(end + 4) == 0, u16(end + 8) == u16(end + 10),
              (1...8192).contains(u16(end + 10)) else { throw UpdateError.archive }
        let central = u32(end + 16)
        guard central + u32(end + 12) == end else { throw UpdateError.archive }
        var offset = central
        var expanded = 0
        var records = [Entry]()
        var seen = Set<String>()
        var spellings = [String: String]()
        for _ in 0..<u16(end + 10) {
            guard offset + 46 <= end, u32(offset) == 0x02014b50,
                  bytes[offset + 5] == 3, u16(offset + 34) == 0 else { throw UpdateError.archive }
            let flags = u16(offset + 8)
            let method = u16(offset + 10)
            let checksum = u32(offset + 16)
            let size = u32(offset + 20)
            let length = u32(offset + 24)
            let count = u16(offset + 28)
            let nameEnd = offset + 46 + count
            let mode = u16(offset + 40)
            let local = u32(offset + 42)
            expanded += length
            guard flags & ~0x080e == 0, method == 0 || method == 8,
                  expanded <= 1_073_741_824, (1...768).contains(count), nameEnd <= end,
                  local + 30 <= central, u32(local) == 0x04034b50,
                  u16(local + 6) == flags, u16(local + 8) == method, u16(local + 26) == count
            else { throw UpdateError.archive }
            // With a trailing data descriptor the central directory, not the
            // descriptor, supplies the only lengths used for decompression.
            if flags & 8 == 0 {
                guard u32(local + 14) == checksum, u32(local + 18) == size,
                      u32(local + 22) == length else { throw UpdateError.archive }
            }
            let start = local + 30 + count + u16(local + 28)
            let name = bytes[(offset + 46)..<nameEnd]
            guard start + size <= central, name.elementsEqual(bytes[(local + 30)..<(local + 30 + count)]),
                  name.allSatisfy({ $0 >= 32 && $0 < 127 && $0 != 92 && $0 != 58 })
            else { throw UpdateError.archive }
            let directory = name.last == 47
            guard !directory || (length == 0 && checksum == 0),
                  method != 0 || length == size else { throw UpdateError.archive }
            let path = String(decoding: name.dropLast(directory ? 1 : 0), as: UTF8.self)
            let parts = path.components(separatedBy: "/")
            let executable = Channel.binaries.contains(parts.dropFirst().joined(separator: "/"))
            guard parts.first == Channel.app, parts.count <= 24, directory || parts.count > 1,
                  parts.count == 1 || parts[1] == "Contents",
                  mode == (directory ? 0o040755 : (executable ? 0o100755 : 0o100644)),
                  seen.insert(path.lowercased()).inserted else { throw UpdateError.archive }
            var prefix = ""
            for part in parts {
                guard !part.isEmpty, part.utf8.count <= 255, !part.hasPrefix(".")
                else { throw UpdateError.archive }
                prefix += "/" + part
                let folded = prefix.lowercased()
                guard spellings[folded, default: prefix] == prefix else { throw UpdateError.archive }
                spellings[folded] = prefix
            }
            records.append(Entry(path: parts, directory: directory, compressed: start..<(start + size),
                                 length: length, method: method, checksum: checksum))
            offset = nameEnd + u16(offset + 30) + u16(offset + 32)
        }
        guard offset == end else { throw UpdateError.archive }
        return records
    }

    func write(_ entry: Entry, to fd: Int32) throws {
        guard let start = bytes.baseAddress?.advanced(by: entry.compressed.lowerBound) else { throw UpdateError.archive }
        var checksum: uLong = 0
        var written = 0
        func output(_ data: UnsafeRawPointer, _ size: Int) throws {
            guard written + size <= entry.length else { throw UpdateError.archive }
            checksum = crc32(checksum, data.assumingMemoryBound(to: UInt8.self), uInt(size))
            var offset = 0
            while offset < size {
                let n = Darwin.write(fd, data.advanced(by: offset), size - offset)
                guard n > 0 else { throw UpdateError.storage }
                offset += n
            }
            written += size
        }
        if entry.method == 0 {
            try output(start, entry.compressed.count)
        } else {
            var stream = z_stream()
            guard inflateInit2_(&stream, -15, zlibVersion(), Int32(MemoryLayout<z_stream>.size)) == Z_OK
            else { throw UpdateError.archive }
            defer { inflateEnd(&stream) }
            stream.next_in = UnsafeMutablePointer(mutating: start.assumingMemoryBound(to: UInt8.self))
            stream.avail_in = uInt(entry.compressed.count)
            let capacity = 65536
            let buffer = UnsafeMutablePointer<UInt8>.allocate(capacity: capacity)
            defer { buffer.deallocate() }
            while true {
                stream.next_out = buffer
                stream.avail_out = uInt(capacity)
                let status = inflate(&stream, Z_NO_FLUSH)
                try output(buffer, capacity - Int(stream.avail_out))
                if status == Z_STREAM_END { break }
                guard status == Z_OK else { throw UpdateError.archive }
            }
            guard stream.avail_in == 0 else { throw UpdateError.archive }
        }
        guard written == entry.length, checksum == uLong(entry.checksum) else { throw UpdateError.archive }
    }

    func extract(_ entry: Entry, into root: Int32) throws {
        var dir = dup(root)
        guard dir >= 0 else { throw UpdateError.storage }
        defer { close(dir) }
        for part in entry.path.dropLast(entry.directory ? 0 : 1) {
            guard mkdirat(dir, part, 0o755) == 0 || errno == EEXIST else { throw UpdateError.storage }
            let child = openat(dir, part, O_DIRECTORY | O_NOFOLLOW | O_RDONLY | O_CLOEXEC)
            guard child >= 0 else { throw UpdateError.storage }
            close(dir)
            dir = child
            guard fchmod(dir, 0o755) == 0 else { throw UpdateError.storage }
        }
        if entry.directory { return }
        let path = entry.path.dropFirst().joined(separator: "/")
        let mode: mode_t = Channel.binaries.contains(path) ? 0o755 : 0o644
        let fd = openat(dir, entry.path.last!, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw UpdateError.storage }
        defer { close(fd) }
        try write(entry, to: fd)
        guard fchmod(fd, mode) == 0, fsync(fd) == 0 else { throw UpdateError.storage }
    }
}

func unpack(_ bytes: Data, into directory: URL) throws {
    guard bytes.count <= Channel.maxZip,
          try FileManager.default.contentsOfDirectory(atPath: directory.path).isEmpty
    else { throw UpdateError.archive }
    let root = open(directory.path, O_DIRECTORY | O_NOFOLLOW | O_RDONLY | O_CLOEXEC)
    guard root >= 0 else { throw UpdateError.storage }
    defer { close(root) }
    try bytes.withUnsafeBytes { (buffer: UnsafeRawBufferPointer) in
        let zip = Zip(bytes: buffer)
        for entry in try zip.entries() {
            try zip.extract(entry, into: root)
        }
    }
}
