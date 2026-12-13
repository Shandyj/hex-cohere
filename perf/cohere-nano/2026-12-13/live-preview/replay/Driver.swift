import Foundation

@main
struct Driver {
    struct Result: Encodable {
        let text: String
        let words: [Engine.Word]
        let ms: Double
        let alignErr: Bool
    }
    static func main() throws {
        let engine = try Engine(folder: URL(fileURLWithPath: CommandLine.arguments[1]), decoderPrecision: .int4)
        try engine.keepWarm()
        let input = FileHandle.standardInput
        let output = FileHandle.standardOutput
        let encoder = JSONEncoder()
        while true {
            let header = input.readData(ofLength: 4)
            if header.isEmpty { break }
            precondition(header.count == 4)
            let signed = Int(header.withUnsafeBytes { $0.loadUnaligned(as: Int32.self) })
            precondition(abs(signed) <= 16_000*65 && signed != 0)
            try autoreleasepool {
                let bytes = input.readData(ofLength: 4*abs(signed))
                precondition(bytes.count == 4*abs(signed))
                var audio = [Float](repeating: 0, count: abs(signed))
                _ = audio.withUnsafeMutableBytes { bytes.copyBytes(to: $0) }
                let begin = DispatchTime.now().uptimeNanoseconds
                let out = try engine.transcribe(audio, mode: .clean, language: "en", timestamps: signed < 0)
                let duration = Double(DispatchTime.now().uptimeNanoseconds - begin) / 1e6
                var data = try encoder.encode(Result(text:out.text, words:out.words, ms:duration, alignErr:out.alignmentError != nil))
                data.append(10)
                output.write(data)
            }
        }
    }
}
