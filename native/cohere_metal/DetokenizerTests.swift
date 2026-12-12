import Foundation

@main
struct DetokenizerTests {
    static func main() throws {
        let folder = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
        let original = try UpstreamDetokenizer(folder: folder)
        let optimized = try Detokenizer(folder: folder)
        let data = try Data(contentsOf: folder.appendingPathComponent("vocab.json"))
        struct Vocabulary: Decodable { let pieces: [String] }
        let pieces = try JSONDecoder().decode(Vocabulary.self, from: data).pieces
        for id in pieces.indices {
            try check([id], original, optimized)
        }
        try check(Array(pieces.indices), original, optimized)

        // Use a small independent vocabulary for boundaries that need not
        // exist in any particular export, including malformed UTF-8.
        let scratch = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
        let fixture: [String: Any] = [
            "pieces": ["▁hello", "one▁two", "<0xF0>", "<0x9F>", "<0x98>", "<0x80>",
                       "<special>", " \t\n", "<0xE2>", "<0x96>", "<0x81>", "▁", "<0xGG>"],
            "special": [6],
        ]
        try JSONSerialization.data(withJSONObject: fixture)
            .write(to: scratch.appendingPathComponent("vocab.json"))
        let reference = try UpstreamDetokenizer(folder: scratch)
        let candidate = try Detokenizer(folder: scratch)
        for ids in [
            [], [0], [0, 11, 1], [7, 0, 7], [7, 11], [2, 3, 4, 5],
            [0, 2, 6, 3, 4, 5, 1], [8, 9, 10], [2, 3], [12], [6],
            [Int.min, -1, 0, 6, 13, Int.max],
        ] {
            try check(ids, reference, candidate)
        }
        print("Detokenizer parity passed for \(pieces.count) pieces and boundary cases")
    }

    private static func check(
        _ ids: [Int], _ reference: UpstreamDetokenizer, _ candidate: Detokenizer
    ) throws {
        guard candidate.decode(ids).utf8.elementsEqual(reference.decode(ids).utf8) else {
            throw NSError(domain: "DetokenizerTests", code: 1, userInfo: [
                NSLocalizedDescriptionKey: "Decoded bytes differ for IDs starting with \(ids.prefix(8))",
            ])
        }
    }
}
