import Foundation

/// Match upstream Tokenizer.swift, but expand only the pieces used by this
/// transcript. Keep JSON validation eager so a bad vocabulary fails at load.
final class Detokenizer {
    private struct Vocab: Decodable {
        let pieces: [String]
        let special: [Int]
    }

    private let pieces: [String]
    private let special: Set<Int>

    init(folder: URL) throws {
        let data = try Data(contentsOf: folder.appendingPathComponent("vocab.json"))
        let vocab = try JSONDecoder().decode(Vocab.self, from: data)
        pieces = vocab.pieces
        special = Set(vocab.special)
    }

    func decode(_ ids: [Int]) -> String {
        var bytes: [UInt8] = []
        for id in ids where pieces.indices.contains(id) && !special.contains(id) {
            let piece = pieces[id]
            if piece.hasPrefix("<0x"), piece.count == 6, piece.hasSuffix(">"),
               let byte = UInt8(piece.dropFirst(3).prefix(2), radix: 16) {
                bytes.append(byte)
            } else {
                // Normalize each piece before joining. Fallback bytes can
                // themselves encode a literal ▁, which must survive unchanged.
                bytes.append(contentsOf: piece.replacingOccurrences(of: "\u{2581}", with: " ").utf8)
            }
        }
        var text = String(decoding: bytes, as: UTF8.self)
        if text.hasPrefix(" ") { text.removeFirst() }
        return text.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}
