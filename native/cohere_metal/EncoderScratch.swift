// Appended to Engine.swift in OUT_DIR so sizing uses the same private Split-K
// selector as resolveEncoder. The bridge serializes all work on cohereQueue.
extension Engine {
    private static let stripeRows = 192
    private static let channelBytes = 256 * MemoryLayout<Float16>.stride

    // Only the full model's disposable drafts use this path. Keep one
    // batch in flight so a failed release check returns the shared scratch
    // to the real request after at most that batch. Carry the same residual
    // across batches without changing a layer's arithmetic or audio context.
    private func encodeDraft(samples: Int, T: Int, T1: Int, T2: Int, T3: Int,
                             cancelled: () -> Bool) throws -> Double {
        let batch = 6
        var seconds = 0.0
        for start in stride(from: 0, to: encRefs.layers.count, by: batch) {
            if cancelled() { throw CancellationError() }
            guard let cb = gpu.queue.makeCommandBuffer() else {
                throw EngineError.badModel("could not allocate draft command buffer")
            }
            let pass = Pass(cb)
            if start == 0 {
                encodeMel(pass, samples: samples, T: T, audio: audioBuf, mel: melBuf, stats: melStats)
            }
            let end = min(start + batch, encRefs.layers.count)
            encodeEncoder(pass, T: T, T1: T1, T2: T2, T3: T3, layers: start..<end)
            pass.end()
            cb.commit()
            cb.waitUntilCompleted()
            if let error = cb.error { throw error }
            seconds += cb.gpuEndTime - cb.gpuStartTime
        }
        if cancelled() { throw CancellationError() }
        return seconds
    }

    // Partial storage is Float[planes, sk, M, N]. resolveEncoder selects an
    // operation at a representative M, then GemmMat.pick uses it up to the
    // *end* of that bucket. Include both weight types for mixed encoders.
    private static func partialBytes(rows: Int, dim: Int, ffn: Int) -> Int {
        let shapes: [(Int, Int, Epi)] = [
            (dim, 4096, .float), (ffn, dim, .swiglu), (dim, ffn, .residual),
            (3 * dim, dim, .store), (dim, dim, .residual), (dim, dim, .glu)
        ]
        let buckets = [(38, 50), (75, 110), (138, 190), (213, 250), (400, 2000), (4600, Int.max)]
        var bytes = 0
        for (n, k, epi) in shapes {
            let planes = (epi == .swiglu || epi == .glu) ? 2 : 1
            for (m, upper) in buckets {
                for profile in GPUProfile.allCases {
                    for q8 in [false, true] {
                        if let split = gemmSplitK(profile: profile, isQ8: q8, M: m, N: n, K: k, epi: epi) {
                            bytes = max(bytes, planes * split.sk * min(rows, upper) * n * MemoryLayout<Float>.stride)
                        }
                    }
                }
                if upper >= rows { break }
            }
        }
        return bytes
    }

    // Both inference and Hessian calibration must use the striped pass.
    func encodeSubsampler(_ pass: Pass, T: Int, T1: Int, T2: Int, T3: Int) {
        let threads = MTLSize(width: 256, height: 1, depth: 1)
        func dw(_ input: MTLBuffer, _ output: MTLBuffer, Ti: Int, To: Int, Fi: Int,
                wOff: Int, bOff: Int, base: Int = 0, halo: Int = 0) {
            let e = pass.begin("sub_dw")
            e.setComputePipelineState(encRefs.subDw)
            e.setBuffer(input, offset: 0, index: 0)
            e.setBuffer(convW, offset: wOff, index: 1)
            e.setBuffer(model.buffer, offset: bOff, index: 2)
            e.setBuffer(output, offset: base * (Fi / 2) * Self.channelBytes, index: 3)
            var dims = SIMD4<Int32>(Int32(Ti), Int32(To), Int32(Fi), Int32(halo))
            e.setBytes(&dims, length: 16, index: 4)
            e.dispatchThreadgroups(MTLSize(width: 1, height: Fi / 8, depth: To), threadsPerThreadgroup: threads)
        }

        // Depthwise row r reads conv rows 2r-1...2r+1. Recompute the one
        // shared row and clip only at true audio boundaries, never at seams.
        for base in stride(from: 0, to: T2, by: Self.stripeRows) {
            let count = min(Self.stripeRows, T2 - base)
            let start = max(0, 2 * base - 1)
            let rows = min(T1, 2 * (base + count)) - start
            let e = pass.begin("sub_conv0")
            e.setComputePipelineState(encRefs.subConv0)
            e.setBuffer(melBuf, offset: 0, index: 0)
            e.setBuffer(convW, offset: encRefs.subConv0W, index: 1)
            e.setBuffer(model.buffer, offset: encRefs.subConv0B, index: 2)
            e.setBuffer(sub0, offset: 0, index: 3)
            var dims = SIMD4<Int32>(Int32(T), Int32(rows), Int32(start), 0)
            e.setBytes(&dims, length: 16, index: 4)
            e.setBuffer(melStats, offset: 0, index: 5)
            e.dispatchThreadgroups(MTLSize(width: 1, height: 16, depth: rows), threadsPerThreadgroup: threads)
            dw(sub0, sub1, Ti: rows, To: count, Fi: 64, wOff: encRefs.subDw1W, bOff: encRefs.subDw1B,
               base: base, halo: 2 * base - start)
        }
        gemm(pass, "gemm silu 256x256", x: (sub1, 0), mat: encRefs.subPw1, out: (sub1p, 0), M: T2 * 32, N: 256, K: 256)
        dw(sub1p, sub2, Ti: T2, To: T3, Fi: 32, wOff: encRefs.subDw2W, bOff: encRefs.subDw2B)
        gemm(pass, "gemm silu 256x256", x: (sub2, 0), mat: encRefs.subPw2, out: (sub2p, 0), M: T3 * 16, N: 256, K: 256)
        let D = cfg.encoder.dim
        gemm(pass, "gemm float \(D)x4096", x: (sub2p, 0), mat: encRefs.subOut, out: (x, 0), M: T3, N: D, K: 4096)
    }
}
