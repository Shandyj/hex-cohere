"""Port of the checked Engine.swift overrides in fork/cohere-dev's build.rs."""
from pathlib import Path
import sys


M4_FULL_TILES = """        case .apple9Compact:
            // Direct GEMM tiles verified end-to-end on Apple M4 (10-core apple9Compact) for Full 2.15B.
            // Keeps >= 2 simdgroups for DRAM coalescing, never assigns 16x32/4 or 32x16/4 to residual
            // shapes, avoids Split-K drift, and preserves 16x32/2 on M > 250 to avoid register spill.
            if isQ8 {
                switch (N, K, paired) {
                case (3840, 1280, true):
                    return M <= 190 ? (16, 32, 2) : M <= 250 ? (32, 32, 2) : (16, 32, 2)
                case (1280, 3840, false):
                    return M <= 50 ? (16, 32, 2) : M <= 110 ? (16, 64, 4) : M <= 190 ? (16, 32, 2) : M <= 250 ? (32, 32, 2) : (16, 32, 2)
                case (3840, 1280, false):
                    return M <= 110 ? (16, 32, 2) : M <= 190 ? (16, 64, 4) : M <= 250 ? (32, 64, 4) : (16, 32, 2)
                case (1280, 1280, true):
                    return M <= 50 ? (16, 32, 2) : M <= 250 ? (16, 64, 4) : (16, 32, 2)
                case (1280, 1280, false):
                    return M <= 50 ? (8, 64, 4) : (16, 32, 2)
                default: break
                }
            }
            switch (N, K, paired) {
            case (1280, 4096, false):  return M <= 110 ? (16, 64, 4) : M <= 250 ? (16, 32, 2) : (16, 64, 4)
            case (16384, 1280, false): return M <= 50 ? (16, 64, 2) : M <= 110 ? (16, 128, 4) : M <= 190 ? (32, 64, 2) : M <= 250 ? (32, 128, 4) : (16, 64, 2)"""


def stage(source):
    def replace(before, after):
        nonlocal source
        if source.count(before) != 1:
            raise SystemExit(f"Review cohere-metal override: {before}")
        source = source.replace(before, after)

    # Reuse a cached GPU (device + queue + compiled MTLLibrary + pipeline cache) across reloads/swaps.
    replace(
        "    public convenience init(folder: URL = Model.defaultFolder, decoderPrecision: DecoderPrecision,\n"
        "                            encoder: EncoderBackend = .gpu) throws {\n"
        "        try self.init(folder: folder, int4: decoderPrecision.int4Roles, encoder: encoder)\n"
        "    }\n\n"
        "    public init(folder: URL = Model.defaultFolder, int4: Set<Role> = Set(Role.allCases), rows: [Role: Int] = [:],\n"
        "                encoder: EncoderBackend = .gpu) throws {\n"
        "        gpu = try GPU()",
        "    public convenience init(folder: URL = Model.defaultFolder, decoderPrecision: DecoderPrecision,\n"
        "                            encoder: EncoderBackend = .gpu, gpu: GPU? = nil) throws {\n"
        "        try self.init(folder: folder, int4: decoderPrecision.int4Roles, encoder: encoder, gpu: gpu)\n"
        "    }\n\n"
        "    public init(folder: URL = Model.defaultFolder, int4: Set<Role> = Set(Role.allCases), rows: [Role: Int] = [:],\n"
        "                encoder: EncoderBackend = .gpu, gpu sharedGPU: GPU? = nil) throws {\n"
        "        gpu = try sharedGPU ?? GPU()",
    )

    load = "        model = try Model(device: gpu.device, folder: folder)"
    replace(load, load + "\n        prefetchWeights(model.buffer, on: gpu.queue)")
    profiler = "    public var profiler: Profiler?"
    replace(profiler, profiler + "\n    var draftCancelled: (() -> Bool)?")
    replace("through lastCapture: Int? = nil) {",
            "through lastCapture: Int? = nil, from firstLayer: Int = 0) {")
    sub = "encodeSubsampler(pass, T: T, T1: T1, T2: T2, T3: T3)"
    replace(sub, "if firstLayer == 0 { " + sub + " }")
    replace("for i in 0..<count {", "for i in firstLayer..<count {")

    # Expose readChunkFromAudioBuf + zero-copy readChunkDirect for Draft.swift's transcribeBuffer.
    old_read_tail = """        let t0 = Date()
        audio.withUnsafeBytes { _ = memcpy(audioBuf.contents(), $0.baseAddress!, $0.count) }
        timing.mel = Date().timeIntervalSince(t0)  // the copy; the features themselves are made on the GPU
        let t1 = Date()
        let d = try decode(T3: T3, cross: enc, mode: mode, language: language, confidence: confidence) { pass in
            encodeMel(pass, samples: audio.count, T: T, audio: audioBuf, mel: melBuf, stats: melStats)
            encodeEncoder(pass, T: T, T1: T1, T2: T2, T3: T3, heads: heads)
            heads?.encode(pass, T: T, T3: T3, mel: melBuf, melStats: melStats)
        }
        timing.encoder = d.cb.gpuEndTime - d.cb.gpuStartTime  // GPU time of the encoder
        timing.decoder = Date().timeIntervalSince(t1) - timing.encoder
        timing.cpuEncode = d.cpuEncode
        timing.tokens = d.ids.count
        timing.steps = d.steps
        return (detok.decode(d.ids), timing, d.hitCap, d.ids, d.probs)
    }"""

    new_read_tail = """        let t0 = Date()
        audio.withUnsafeBytes { _ = memcpy(audioBuf.contents(), $0.baseAddress!, $0.count) }
        timing.mel = Date().timeIntervalSince(t0)  // the copy; the features themselves are made on the GPU
        return try readChunkLoaded(sampleCount: audio.count, T: T, T1: T1, T2: T2, T3: T3,
                                   mode: mode, language: language, heads: heads, confidence: confidence, timing: timing)
    }

    func readChunkDirect(_ samples: UnsafeBufferPointer<Float>, mode: Mode, language: String) throws
        -> (text: String, timing: Timing, hitCap: Bool, ids: [Int], probs: [Float]) {
        var timing = Timing()
        let (T, T1, T2, T3) = frames(samples.count)
        guard T >= 2 else { return ("", timing, false, [], []) }
        let t0 = Date()
        if let base = samples.baseAddress, samples.count > 0 {
            _ = memcpy(audioBuf.contents(), base, samples.count * MemoryLayout<Float>.stride)
        }
        timing.mel = Date().timeIntervalSince(t0)
        return try readChunkLoaded(sampleCount: samples.count, T: T, T1: T1, T2: T2, T3: T3,
                                   mode: mode, language: language, heads: nil, confidence: false, timing: timing)
    }

    private func readChunkLoaded(sampleCount: Int, T: Int, T1: Int, T2: Int, T3: Int,
                                 mode: Mode, language: String, heads: AlignmentHeads?, confidence: Bool,
                                 timing initialTiming: Timing) throws
        -> (text: String, timing: Timing, hitCap: Bool, ids: [Int], probs: [Float]) {
        var timing = initialTiming
        let t1 = Date()
        var draftPrefix: (seconds: Double, tailStart: Int, pending: MTLCommandBuffer?)?
        if let draftCancelled, heads == nil {
            draftPrefix = try encodeDraftPrefix(samples: sampleCount, T: T, T1: T1, T2: T2, T3: T3, cancelled: draftCancelled)
        }
        let d: (ids: [Int], probs: [Float], cb: MTLCommandBuffer, steps: Int, cpuEncode: Double, hitCap: Bool)
        do {
            d = try decode(T3: T3, cross: enc, mode: mode, language: language, confidence: confidence) { pass in
                if let p = draftPrefix {
                    if p.tailStart == 0 {
                        encodeMel(pass, samples: sampleCount, T: T, audio: audioBuf, mel: melBuf, stats: melStats)
                    }
                    encodeEncoder(pass, T: T, T1: T1, T2: T2, T3: T3, through: nil, from: p.tailStart)
                    return
                }
                encodeMel(pass, samples: sampleCount, T: T, audio: audioBuf, mel: melBuf, stats: melStats)
                encodeEncoder(pass, T: T, T1: T1, T2: T2, T3: T3, heads: heads)
                heads?.encode(pass, T: T, T3: T3, mel: melBuf, melStats: melStats)
            }
        } catch {
            draftPrefix?.pending?.waitUntilCompleted()
            throw error
        }
        var extraSeconds = draftPrefix?.seconds ?? 0
        if let pending = draftPrefix?.pending {
            pending.waitUntilCompleted()
            if let error = pending.error { throw error }
            extraSeconds += pending.gpuEndTime - pending.gpuStartTime
        }
        timing.encoder = extraSeconds + (d.cb.gpuEndTime - d.cb.gpuStartTime)  // GPU time of the encoder
        timing.decoder = Date().timeIntervalSince(t1) - timing.encoder
        timing.cpuEncode = d.cpuEncode
        timing.tokens = d.ids.count
        timing.steps = d.steps
        return (detok.decode(d.ids), timing, d.hitCap, d.ids, d.probs)
    }"""

    replace(old_read_tail, new_read_tail)
    replace("            if st[1] != 0 { break }",
            "            if st[1] != 0 || draftCancelled?() == true { break }")
    drain = "        for c in inflight { c.waitUntilCompleted() }"
    replace(drain, drain + "\n        if draftCancelled?() == true { throw CancellationError() }")
    replace("        case .apple9Compact:\n            switch (N, K, paired) {", M4_FULL_TILES)
    return source


if __name__ == "__main__":
    path = Path(sys.argv[1])
    path.write_text(stage(path.read_text()))
