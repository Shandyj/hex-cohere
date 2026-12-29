import Metal

extension Engine {
    // Finish can supersede a speculative draft. Submit six upstream layers
    // at a time so a cancelled draft only holds the serial queue for one
    // batch. The last batch also runs the normal encoder output norm.
    func encodeDraft(samples: Int, T: Int, T1: Int, T2: Int, T3: Int,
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
            encodeEncoder(pass, T: T, T1: T1, T2: T2, T3: T3,
                          through: end == encRefs.layers.count ? nil : end - 1, from: start)
            pass.end()
            cb.commit()
            cb.waitUntilCompleted()
            if let error = cb.error { throw error }
            seconds += cb.gpuEndTime - cb.gpuStartTime
        }
        if cancelled() { throw CancellationError() }
        return seconds
    }
}
