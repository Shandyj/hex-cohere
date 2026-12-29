import Accelerate
import Foundation
import Metal

extension Engine {
    /// Limit Full to one six-layer batch so cancellation can release the queue
    /// promptly. Nano overlaps two shorter batches. Both finish in decode.
    func encodeDraftPrefix(samples: Int, T: Int, T1: Int, T2: Int, T3: Int,
                           cancelled: () -> Bool) throws -> (seconds: Double, tailStart: Int, pending: MTLCommandBuffer?) {
        let total = encRefs.layers.count
        let batch = 6
        let depth = cfg.encoder.dim == 1280 ? 1 : 2
        if total <= batch {
            if cancelled() { throw CancellationError() }
            return (0.0, 0, nil)
        }
        let tailStart = ((total - 1) / batch) * batch
        var seconds = 0.0
        var inflight: [MTLCommandBuffer] = []

        func drainOne() throws {
            let done = inflight.removeFirst()
            done.waitUntilCompleted()
            if let error = done.error {
                drainAll()
                throw error
            }
            seconds += done.gpuEndTime - done.gpuStartTime
        }

        func drainAll() {
            for cb in inflight { cb.waitUntilCompleted() }
            inflight.removeAll()
        }

        for start in stride(from: 0, to: tailStart, by: batch) {
            if inflight.count >= depth {
                try drainOne()
            }
            if cancelled() {
                drainAll()
                throw CancellationError()
            }
            guard let cb = gpu.queue.makeCommandBuffer() else {
                drainAll()
                throw EngineError.badModel("could not allocate draft command buffer")
            }
            let pass = Pass(cb)
            if start == 0 {
                encodeMel(pass, samples: samples, T: T, audio: audioBuf, mel: melBuf, stats: melStats)
            }
            let end = min(start + batch, tailStart)
            encodeEncoder(pass, T: T, T1: T1, T2: T2, T3: T3, through: end - 1, from: start)
            pass.end()
            cb.commit()
            inflight.append(cb)
        }
        // Reserve one slot for the final encoder batch in decode.
        while inflight.count >= depth {
            try drainOne()
        }
        if cancelled() {
            drainAll()
            throw CancellationError()
        }
        return (seconds, tailStart, inflight.first)
    }

    /// Copy a borrowed PCM buffer directly into Metal for a single chunk.
    /// Avoids allocating a multi-megabyte Swift `[Float]` copy for clips <= 30 s.
    func transcribeBuffer(_ samples: UnsafeBufferPointer<Float>, mode: Mode, language: String) throws
        -> (text: String, timing: Timing) {
        let limit = Int((cfg.mel.max_clip_s - cfg.mel.overlap_s) * 16000)
        guard samples.count <= limit, let base = samples.baseAddress else {
            return try transcribe(Array(samples), mode: mode, language: language)
        }
        var peak: Float = 0
        vDSP_maxmgv(base, 1, &peak, vDSP_Length(samples.count))
        guard peak >= Engine.silencePeakThreshold else {
            return ("", Timing())
        }
        let r = try readChunkDirect(samples, mode: mode, language: language)
        if r.hitCap {
            // Preserve identical recovery halving on the rare decoder-cap path.
            return try transcribe(Array(samples), mode: mode, language: language)
        }
        return (r.text, r.timing)
    }
}
