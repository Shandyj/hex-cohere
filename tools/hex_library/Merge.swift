import Foundation
import SQLite3

extension Library {
    func installSchema() throws {
        // Leave user_version, the transcript table, FTS and statistics to Blood.
        let ddl = [
            """
            CREATE TABLE hex_library_control(
                id INTEGER PRIMARY KEY, version INTEGER NOT NULL, initial_done INTEGER NOT NULL)
            """,
            "INSERT INTO hex_library_control VALUES(1,1,0)",
            """
            CREATE TABLE hex_library_sources(
                name TEXT PRIMARY KEY, kind TEXT NOT NULL, revision TEXT NOT NULL, checked_ms INTEGER NOT NULL)
            """,
            """
            CREATE TABLE hex_library_runs(
                id INTEGER PRIMARY KEY, started_ms INTEGER NOT NULL, finished_ms INTEGER NOT NULL,
                operation TEXT NOT NULL, counts TEXT NOT NULL)
            """,
            """
            CREATE TABLE hex_library_items(
                target INTEGER PRIMARY KEY, owned INTEGER NOT NULL, initial_import INTEGER NOT NULL,
                baseline TEXT NOT NULL, audio_hash TEXT NOT NULL DEFAULT '',
                audio_identity TEXT NOT NULL DEFAULT '',
                audio_blocked INTEGER NOT NULL DEFAULT 0, updated_ms INTEGER NOT NULL)
            """,
            """
            CREATE TABLE hex_library_origins(
                origin TEXT PRIMARY KEY, source TEXT NOT NULL, target INTEGER NOT NULL,
                metadata TEXT NOT NULL, conflict INTEGER NOT NULL, missing INTEGER NOT NULL DEFAULT 0,
                verified_pair TEXT NOT NULL DEFAULT '',
                updated_ms INTEGER NOT NULL)
            """,
            "CREATE INDEX hex_library_by_target ON hex_library_origins(target)",
            "CREATE INDEX hex_library_by_source ON hex_library_origins(source,missing)",
            "CREATE TABLE hex_library_aliases(fingerprint TEXT PRIMARY KEY, target INTEGER NOT NULL)",
            "CREATE INDEX hex_library_alias_target ON hex_library_aliases(target)",
            "CREATE TABLE hex_library_tombstones(target INTEGER PRIMARY KEY, deleted_ms INTEGER NOT NULL)",
            """
            CREATE TABLE hex_library_pending(
                target INTEGER PRIMARY KEY, token TEXT NOT NULL, file_id TEXT NOT NULL, hash TEXT NOT NULL)
            """,
            // Delete private metadata in the same transaction as the app's
            // delete/clear/prune. Only opaque identifiers and hashes survive.
            """
            CREATE TRIGGER hex_library_deleted AFTER DELETE ON transcripts BEGIN
                INSERT OR IGNORE INTO hex_library_tombstones(target,deleted_ms)
                    SELECT target,CAST(strftime('%s','now') AS INTEGER)*1000
                    FROM hex_library_items WHERE target=old.id;
                UPDATE hex_library_origins SET metadata='',verified_pair='',conflict=0 WHERE target=old.id;
                DELETE FROM hex_library_items WHERE target=old.id;
            END
            """,
            """
            CREATE TRIGGER hex_library_evicted AFTER UPDATE OF audio_path ON transcripts
            WHEN old.audio_path != '' AND new.audio_path = '' BEGIN
                UPDATE hex_library_items SET audio_blocked=1 WHERE target=old.id;
            END
            """
        ]
        try db.transaction {
            for statement in ddl { try db.execute(statement) }
        }
    }

    func transcript(_ target: Int64) throws -> Transcript? {
        let result = try db.query("SELECT \(Transcript.columns) FROM transcripts WHERE id=?", [.int(target)])
        return try result.first.map(Transcript.fromSQL)
    }

    func verify(_ target: Int64, _ expected: Transcript) throws {
        let stored = try transcript(target)
        try require(try stored?.signature() == expected.signature(), .verification)
    }

    func merge(_ entries: [Incoming]) throws {
        for start in stride(from: 0, to: entries.count, by: 16) {
            let end = min(start + 16, entries.count)
            try db.transaction {
                try require(try Retention(db) == retention, .busy)
                for incoming in entries[start..<end] {
                    counts.scanned += 1
                    if incoming.declaredBytes > 0 { counts.declaredAudio += 1 }
                    if let target = try reconcile(incoming), options.audio {
                        if incoming.rejectedLink {
                            counts.unsafeAudio += 1
                        } else if incoming.declaredBytes > 0 {
                            audioQueue.append((target, incoming))
                        }
                    }
                }
            }
        }
    }

    private func reconcile(_ incoming: Incoming) throws -> Int64? {
        let value = incoming.value
        if incoming.cancelled || (value.raw.isEmpty && value.final.isEmpty && incoming.declaredBytes == 0) {
            counts.ignored += 1
            return nil
        }
        let signature = value.fingerprint
        let key: SQLRow = [.text(incoming.key)]
        let origin = try db.query("""
            SELECT target,metadata,conflict,missing FROM hex_library_origins WHERE origin=?
            """, key).first
        let alias = try db.query("""
            SELECT target FROM hex_library_aliases WHERE fingerprint=?
            """, [.text(signature)]).first?.first?.number()
        let linked = try origin?[0].number()
        let missing = try origin?[3].number() == 1
        if linked == 0 || alias == 0 || missing {
            counts.tombstoned += 1
            return nil
        }
        if !retention.allows(value.created) {
            // Remember excluded identities as well as text hashes. Widening
            // retention later cannot re-import a discarded version.
            if linked == nil { try record(incoming, target: 0, conflict: false) }
            try remember(signature, target: 0)
            counts.expired += 1
            return nil
        }
        var target = linked ?? alias
        if let id = target {
            let deleted = try db.count("SELECT count(*) FROM hex_library_tombstones WHERE target=?", [.int(id)])
            if try deleted != 0 || transcript(id) == nil {
                if linked == nil { try record(incoming, target: 0, conflict: false) }
                try remember(signature, target: 0)
                counts.tombstoned += 1
                return nil
            }
        }
        if target == nil {
            let matches = try db.query("""
                SELECT id FROM transcripts WHERE created_ms=? AND raw_text=? AND final_text=?
                ORDER BY id LIMIT 2
                """, [.int(value.created), .text(value.raw), .text(value.final)])
            if matches.count > 1 {
                counts.conflicts += 1
                return nil
            }
            target = try matches.first?.first?.number()
        }
        let inserted = target == nil
        if inserted {
            try db.execute("""
                INSERT INTO transcripts(\(Transcript.columns)) VALUES(\(Transcript.placeholders))
                """, value.values)
            target = sqlite3_last_insert_rowid(db.handle)
            counts.inserted += 1
        }
        guard let id = target, id > 0, var current = try transcript(id) else { throw Failure.verification }
        if inserted { try verify(id, value) }
        let item = try db.query("""
            SELECT owned,baseline FROM hex_library_items WHERE target=?
            """, [.int(id)]).first
        if item == nil {
            try db.execute("""
                INSERT INTO hex_library_items(target,owned,initial_import,baseline,updated_ms)
                VALUES(?,?,?,?,?)
                """, [.int(id), .int(inserted ? 1 : 0), .int(initial ? 1 : 0),
                      .text(try current.signature()), .int(started)])
        }
        let metadataChanged = try origin?[1].string().utf8.elementsEqual(incoming.metadata.utf8) != true
        var conflict = alias != nil && alias != id
        var changed = false
        var desired = value
        desired.audioPath = current.audioPath
        desired.audioBytes = current.audioBytes
        if try current.signature() != desired.signature() {
            let owner = try item?[0].number() == 1
            let untouched = try item?[1].string() == current.signature()
            let single = try db.count("SELECT count(*) FROM hex_library_origins WHERE target=?", [.int(id)]) == 1
            // Only a unique source may advance its own unchanged row. Existing
            // app rows and local edits stay intact, with the incoming version
            // retained on the origin for inspection.
            if !conflict && owner && untouched && single && linked != nil && metadataChanged {
                try db.execute("UPDATE transcripts SET \(Transcript.assignments) WHERE id=?",
                               desired.values + [.int(id)])
                try verify(id, desired)
                try db.execute("""
                    UPDATE hex_library_items SET baseline=?,updated_ms=?,initial_import=0 WHERE target=?
                    """, [.text(try desired.signature()), .int(started), .int(id)])
                current = desired
                changed = true
            } else if current.fingerprint != signature || (owner && !untouched) {
                conflict = true
            }
        }
        if conflict { counts.conflicts += 1 }
        else if changed { counts.updated += 1 }
        else if !inserted && linked == nil { counts.matched += 1 }
        else if !inserted { counts.unchanged += 1 }
        let previousConflict = try origin?[2].number()
        if metadataChanged || previousConflict != (conflict ? 1 : 0) {
            try record(incoming, target: id, conflict: conflict)
        }
        if !conflict {
            if alias == nil { try remember(signature, target: id) }
            return id
        }
        return nil
    }

    private func remember(_ fingerprint: String, target: Int64) throws {
        try db.execute("INSERT OR IGNORE INTO hex_library_aliases(fingerprint,target) VALUES(?,?)",
                       [.text(fingerprint), .int(target)])
    }

    private func record(_ incoming: Incoming, target: Int64, conflict: Bool) throws {
        try db.execute("""
            INSERT INTO hex_library_origins(origin,source,target,metadata,conflict,updated_ms)
            VALUES(?,?,?,?,?,?) ON CONFLICT(origin) DO UPDATE SET
            metadata=excluded.metadata,conflict=excluded.conflict,updated_ms=excluded.updated_ms
            """, [.text(incoming.key), .text(incoming.source), .int(target),
                  .text(target == 0 ? "" : incoming.metadata), .int(conflict ? 1 : 0), .int(started)])
    }

    func markMissing(_ sources: [Source], entries: [Incoming]) throws {
        let present = Set(entries.map(\.key))
        for source in sources {
            let previous = try db.query("""
                SELECT origin FROM hex_library_origins WHERE source=? AND missing=0 AND target>0
                """, [.text(source.spec.name)])
            let missing = try previous.map { try $0[0].string() }.filter { !present.contains($0) }
            for index in stride(from: 0, to: missing.count, by: 64) {
                try db.transaction {
                    for origin in missing[index..<min(index + 64, missing.count)] {
                        try db.execute("""
                            UPDATE hex_library_origins SET missing=1,metadata='',updated_ms=? WHERE origin=?
                            """, [.int(started), .text(origin)])
                        counts.disappeared += 1
                    }
                }
            }
        }
    }
}
