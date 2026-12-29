import CryptoKit
import Darwin
import Foundation

private let recordingLimit: Int64 = 512 * 1024 * 1024

// The two native writers emit canonical mono PCM16 WAV with a 44-byte
// header. Do not decode, trim, resample, synthesise or follow a stored path.
struct Recording {
    let directory: Directory
    let name: String
    let stamp: FileStamp

    init(_ directory: Directory, name: String, bytes: Int64, strict: Bool) throws {
        guard let info = try directory.entry(name, strict: strict) else { throw Failure.io }
        try require(info.size == bytes && bytes > 44 && bytes <= recordingLimit, .invalid)
        self.directory = directory
        self.name = name
        stamp = info
    }

    func verifyHeader(_ data: Data) throws {
        func field(_ start: Int, _ size: Int) -> Int64 {
            var result: Int64 = 0
            for i in 0..<size { result |= Int64(data[start + i]) << (8 * i) }
            return result
        }
        let rate = field(24, 4)
        try require(data[0..<4].elementsEqual("RIFF".utf8) && field(4, 4) == stamp.size - 8)
        try require(data[8..<16].elementsEqual("WAVEfmt ".utf8) && field(16, 4) == 16)
        try require(field(20, 2) == 1 && field(22, 2) == 1 && (rate == 16_000 || rate == 48_000))
        try require(field(28, 4) == rate * 2 && field(32, 2) == 2 && field(34, 2) == 16)
        try require(data[36..<40].elementsEqual("data".utf8) && field(40, 4) == stamp.size - 44)
        try require(stamp.size % 2 == 0)
    }

    func hash(copyTo output: Descriptor? = nil) throws -> String {
        let file = try directory.openFile(name)
        try require(try file.stamp() == stamp, .busy)
        var remaining = stamp.size
        var hasher = SHA256()
        while remaining > 0 {
            let data = try file.readBlock(Int(min(remaining, 256 * 1024)))
            if remaining == stamp.size { try verifyHeader(data) }
            hasher.update(data: data)
            try output?.write(data)
            remaining -= Int64(data.count)
        }
        try require(try file.stamp() == stamp && directory.entry(name) == stamp, .busy)
        return Data(hasher.finalize()).base64EncodedString()
    }
}

extension Library {
    private func room(for bytes: Int64) throws -> Bool {
        let total = try db.count("SELECT total_audio_bytes FROM transcript_stats WHERE id=1")
        return total >= 0 && bytes <= recordingLimit && total <= recordingLimit - bytes
    }

    private func localLeaf(_ target: Int64) -> String { "rec-\(target).wav" }

    private func localPath(_ target: Int64) -> String {
        options.profile.path + "/recordings/" + localLeaf(target)
    }

    private func localRecording(_ target: Int64, _ row: Transcript, strict: Bool) throws -> Recording {
        guard let directory = recordings, row.audioPath.utf8.elementsEqual(localPath(target).utf8) else {
            throw Failure.unsafe
        }
        return try Recording(directory, name: localLeaf(target), bytes: row.audioBytes, strict: strict)
    }

    private func verifiedPair(_ source: FileStamp, _ destination: FileStamp) -> String {
        digest(source.revision + "|" + destination.revision)
    }

    private func rememberPair(_ pair: String, _ incoming: Incoming) throws {
        try db.execute("UPDATE hex_library_origins SET verified_pair=? WHERE origin=? AND verified_pair!=?",
                       [.text(pair), .text(incoming.key), .text(pair)])
    }

    func importAudio(_ target: Int64, _ incoming: Incoming) throws {
        guard let row = try transcript(target), retention.allows(row.created),
              let item = try db.query("""
                  SELECT baseline,audio_hash,audio_blocked FROM hex_library_items WHERE target=?
                  """, [.int(target)]).first else { return }
        guard try item[2].number() == 0, try item[0].string() == row.signature() else {
            counts.conflicts += 1
            return
        }
        guard let source = incoming.audioDirectory else {
            counts.missingAudio += 1
            return
        }
        let original: Recording
        do {
            original = try Recording(source, name: incoming.audioLeaf, bytes: incoming.declaredBytes, strict: false)
        } catch Failure.io {
            counts.missingAudio += 1
            return
        } catch {
            counts.unsafeAudio += 1
            return
        }
        let saved = try item[1].string()
        if !row.audioPath.isEmpty || row.audioBytes != 0 || !saved.isEmpty {
            // A missing or replaced local recording is never repaired by
            // reimport. This also covers app eviction and manual unlink.
            do {
                if !simulatedAudio.contains(target) {
                    let local = try localRecording(target, row, strict: !saved.isEmpty)
                    let pair = verifiedPair(original.stamp, local.stamp)
                    if !options.audit, try db.count("""
                        SELECT count(*) FROM hex_library_origins WHERE origin=? AND verified_pair=?
                        """, [.text(incoming.key), .text(pair)]) == 1 {
                        return
                    }
                    let sourceHash = try original.hash()
                    let verified = try local.hash()
                    if verified != sourceHash || (!saved.isEmpty && saved != verified) {
                        counts.conflicts += 1
                        return
                    }
                    try rememberPair(pair, incoming)
                } else if try saved != original.hash() {
                    counts.conflicts += 1
                    return
                }
                counts.verifiedAudio += 1
            } catch Failure.io {
                counts.missingAudio += 1
            } catch Failure.busy {
                throw Failure.busy
            } catch Failure.database {
                throw Failure.database
            } catch {
                counts.unsafeAudio += 1
            }
            return
        }
        if try !room(for: original.stamp.size) {
            counts.cappedAudio += 1
            return
        }
        let leaf = localLeaf(target)
        if try recordings?.entry(leaf, strict: true) != nil {
            counts.conflicts += 1
            return
        }
        do {
            if dry {
                let hash = try original.hash()
                try attach(target, row: row, bytes: original.stamp.size, hash: hash, identity: "")
                simulatedAudio.insert(target)
            } else {
                try stage(target, row: row, original: original, incoming: incoming)
            }
            counts.copiedAudio += 1
            counts.copiedBytes += original.stamp.size
        } catch Failure.invalid {
            try recoverFiles()
            counts.unsafeAudio += 1
        }
    }

    private func stage(_ target: Int64, row: Transcript, original: Recording, incoming: Incoming) throws {
        if recordings == nil {
            recordings = try options.profile.child("recordings", strict: true, create: true)
        }
        guard let directory = recordings else { throw Failure.io }
        let token = UUID().uuidString
        let temporary = ".hex-library-\(token).part"
        let staging = try directory.exclusiveFile(temporary)
        let identity = try staging.stamp(strict: true).identity
        do {
            try db.execute("INSERT INTO hex_library_pending(target,token,file_id,hash) VALUES(?,?,?,'')",
                           [.int(target), .text(token), .text(identity)])
        } catch {
            if (try? directory.entry(temporary)?.identity) == identity {
                _ = unlinkat(directory.fd, temporary, 0)
            }
            throw error
        }
        // All audio I/O and hashing happen outside a SQLite write transaction.
        let hash = try original.hash(copyTo: staging)
        try require(fsync(staging.fd) == 0, .io)
        let copy = try Recording(directory, name: temporary, bytes: original.stamp.size, strict: true)
        try require(try copy.stamp.identity == identity && copy.hash() == hash, .verification)
        try db.execute("UPDATE hex_library_pending SET hash=? WHERE target=?", [.text(hash), .int(target)])
        try directory.validate()
        try db.transaction {
            try attach(target, row: row, bytes: original.stamp.size, hash: hash, identity: identity)
            try require(try directory.entry(temporary, strict: true) == copy.stamp, .busy)
            try require(renameatx_np(directory.fd, temporary, directory.fd,
                                     localLeaf(target), UInt32(RENAME_EXCL)) == 0, .io)
            guard let published = try directory.entry(localLeaf(target), strict: true),
                  published.identity == identity else { throw Failure.verification }
            try rememberPair(verifiedPair(original.stamp, published), incoming)
            try db.execute("DELETE FROM hex_library_pending WHERE target=?", [.int(target)])
        }
        counts.verifiedAudio += 1
    }

    private func attach(_ target: Int64, row: Transcript, bytes: Int64, hash: String, identity: String) throws {
        try require(try Retention(db) == retention && retention.allows(row.created), .busy)
        try require(try room(for: bytes), .busy)
        try verify(target, row)
        var updated = row
        updated.audioPath = localPath(target)
        updated.audioBytes = bytes
        try db.execute("UPDATE transcripts SET audio_path=?,audio_bytes=? WHERE id=?",
                       [.text(updated.audioPath), .int(bytes), .int(target)])
        try verify(target, updated)
        try db.execute("""
            UPDATE hex_library_items SET baseline=?,audio_hash=?,audio_identity=?,updated_ms=? WHERE target=?
            """, [.text(try updated.signature()), .text(hash), .text(identity), .int(started), .int(target)])
    }

    // Pending rows survive a crash between publishing an exclusive filename
    // and committing its link, or between rollback and unlink. Never sweep by
    // glob. Only an exact journalled inode may be removed.
    func recoverFiles() throws {
        let pending = try db.query("SELECT target,token,file_id,hash FROM hex_library_pending")
        if dry && !pending.isEmpty { throw Failure.busy }
        for entry in pending {
            let target = try entry[0].number()
            let token = try entry[1].string()
            let identity = try entry[2].string()
            let hash = try entry[3].string()
            try require(target > 0 && (token.isEmpty || UUID(uuidString: token)?.uuidString == token))
            if let directory = recordings {
                let temporary = ".hex-library-\(token).part"
                let leaf = localLeaf(target)
                if !token.isEmpty, let stamp = try directory.entry(temporary, strict: true) {
                    try require(stamp.identity == identity, .unsafe)
                    try require(unlinkat(directory.fd, temporary, 0) == 0, .io)
                }
                if let stamp = try directory.entry(leaf, strict: true), stamp.identity == identity {
                    try require(try db.count("SELECT count(*) FROM transcripts WHERE audio_path=?",
                                             [.text(localPath(target))]) == 0, .verification)
                    let recording = try Recording(directory, name: leaf, bytes: stamp.size, strict: true)
                    try require(try recording.hash() == hash, .verification)
                    try require(try directory.entry(leaf) == stamp, .busy)
                    try require(unlinkat(directory.fd, leaf, 0) == 0, .io)
                    counts.removedAudio += 1
                }
            }
            try db.execute("DELETE FROM hex_library_pending WHERE target=?", [.int(target)])
        }
    }

    func rollback() throws {
        let imported = try db.query("""
            SELECT target,owned,baseline,audio_hash,audio_identity FROM hex_library_items WHERE initial_import=1
            """)
        for item in imported {
            let target = try item[0].number()
            let owned = try item[1].number() == 1
            let baseline = try item[2].string()
            let hash = try item[3].string()
            guard let row = try transcript(target), try row.signature() == baseline else {
                counts.conflicts += 1
                continue
            }
            var file: Recording?
            if !hash.isEmpty {
                guard let copy = try? localRecording(target, row, strict: true),
                      try copy.stamp.identity == item[4].string(),
                      (try? copy.hash()) == hash else {
                    counts.conflicts += 1
                    continue
                }
                file = copy
            }
            try db.transaction {
                try verify(target, row)
                if let file {
                    try require(try file.directory.entry(file.name) == file.stamp, .busy)
                    try require(try db.count("SELECT count(*) FROM transcripts WHERE audio_path=?",
                                             [.text(row.audioPath)]) == 1, .verification)
                    try db.execute("INSERT INTO hex_library_pending(target,token,file_id,hash) VALUES(?,'',?,?)",
                                   [.int(target), .text(file.stamp.identity), .text(hash)])
                }
                if owned {
                    try db.execute("DELETE FROM transcripts WHERE id=?", [.int(target)])
                    counts.removed += 1
                } else if file != nil {
                    try db.execute("UPDATE transcripts SET audio_path='',audio_bytes=0 WHERE id=?", [.int(target)])
                }
                // A deliberate rollback undoes this helper's mapping. Manual
                // deletions have already removed their items and remain blocked.
                for table in ["origins", "aliases", "items", "tombstones"] {
                    try db.execute("DELETE FROM hex_library_\(table) WHERE target=?", [.int(target)])
                }
                try db.execute("UPDATE hex_library_sources SET revision=''")
            }
            if file != nil { try recoverFiles() }
        }
    }
}
