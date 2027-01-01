import Foundation
import Metal

private struct BridgeError: LocalizedError {
    let message: String

    init(_ message: String) {
        self.message = message
    }

    var errorDescription: String? { message }
}

private func describeError(_ error: Error) -> String {
    if let localized = error as? LocalizedError,
       let description = localized.errorDescription,
       !description.isEmpty
    {
        return description
    }
    let fallback = error.localizedDescription
    return fallback.isEmpty ? String(describing: error) : fallback
}

private func writeError(
    _ error: Error,
    to destination: UnsafeMutablePointer<UnsafeMutablePointer<CChar>?>?
) {
    destination?.pointee = strdup(describeError(error))
}

private func writeMessage(
    _ message: String,
    to destination: UnsafeMutablePointer<UnsafeMutablePointer<CChar>?>?
) {
    destination?.pointee = strdup(message)
}

private final class CohereBridgeState {
    private let lock = NSLock()
    private weak var currentEngine: Engine?
    private var keepWarmInFlight = false
    private var loggedKeepWarmError = false
    // Only the serial cohereQueue accesses cached GPU resources and weightTouch.
    private var cachedGPU: GPU?
    private var scratchBuf: MTLBuffer?
    private var weightTouch: MTLCommandBuffer?

    func sharedGPU() throws -> GPU {
        if let gpu = cachedGPU { return gpu }
        let gpu = try GPU()
        cachedGPU = gpu
        scratchBuf = gpu.device.makeBuffer(length: 4, options: .storageModePrivate)
        return gpu
    }

    func register(_ engine: Engine, warmAtLoad: Bool = false) {
        lock.withLock {
            currentEngine = engine
            if warmAtLoad { enqueueWarm(engine) }
        }
    }

    func clearCurrentIfMatches(_ engine: Engine) {
        lock.withLock {
            if currentEngine === engine {
                currentEngine = nil
            }
        }
        // Drain the last mapping reference before a different model can load.
        weightTouch?.waitUntilCompleted()
        weightTouch = nil
    }

    func tryKeepWarm() -> Bool {
        lock.withLock {
            guard let engine = currentEngine, !keepWarmInFlight else { return false }
            enqueueWarm(engine, maintenance: true)
            return true
        }
    }

    // Called with lock held. Publish the initial pass before load returns,
    // so a hotkey tick coalesces with it and transcribe/release follow it.
    private func enqueueWarm(_ engine: Engine, maintenance: Bool = false) {
        keepWarmInFlight = true
        cohereQueue.async { [weak engine] in
            guard let engine else { return }
            defer {
                self.lock.withLock {
                    // A queued load may have registered a different engine.
                    if self.currentEngine === engine { self.keepWarmInFlight = false }
                }
            }
            autoreleasepool {
                do {
                    try self.warm(engine, maintenance: maintenance)
                } catch {
                    // GPU warm-up is best effort. Real inference reports its
                    // own errors to the caller through the usual C interface.
                    if !self.loggedKeepWarmError {
                        self.loggedKeepWarmError = true
                        fputs("[hex-cohere-metal] keepWarm failed: \(describeError(error))\n", stderr)
                    }
                }
            }
        }
    }

    private func warm(_ engine: Engine, maintenance: Bool) throws {
        // Prime all pipelines once at load. Periodic maintenance touches the
        // weight mapping with a 4-byte private blit for both Full and Nano so
        // recording never burns full silence decodes or head-of-line blocks key-up.
        guard maintenance else {
            try engine.keepWarm()
            return
        }
        if let command = weightTouch, command.status != .completed && command.status != .error {
            return
        }
        engine.model.touchResidency()
        // A four-byte blit into a cached private buffer keeps the mapping active
        // without waiting for the GPU to finish.
        weightTouch = prefetchWeights(engine.model.buffer, on: engine.gpu.queue, scratch: scratchBuf)
    }
}

private let cohereQueue = DispatchQueue(label: "anomaly.hex.cohere-metal", qos: .userInteractive)
private let cohereState = CohereBridgeState()

private struct SupportCheck {
    let supported: Bool
    let reason: String?
}

private let cachedSupport: SupportCheck = {
    if ProcessInfo.processInfo.environment["HEX_COHERE_METAL_UNSUPPORTED"] == "1" {
        return SupportCheck(
            supported: false,
            reason: "Turned off by HEX_COHERE_METAL_UNSUPPORTED"
        )
    }
    guard #available(macOS 26, *) else {
        return SupportCheck(
            supported: false,
            reason: "Needs macOS 26 or later"
        )
    }
    guard let device = MTLCreateSystemDefaultDevice(), device.supportsFamily(.apple9) else {
        return SupportCheck(
            supported: false,
            reason: "Needs an Apple M3 or newer GPU"
        )
    }
    guard CohereMetalKernels.folderURL != nil else {
        return SupportCheck(
            supported: false,
            reason: "Metal kernels are missing from the app"
        )
    }
    return SupportCheck(supported: true, reason: nil)
}()

@_cdecl("hex_cohere_metal_supported")
public func hexCohereMetalSupported(
    _ reason: UnsafeMutablePointer<UnsafeMutablePointer<CChar>?>?
) -> Int32 {
    reason?.pointee = nil
    if cachedSupport.supported {
        return 1
    }
    if let message = cachedSupport.reason {
        writeMessage(message, to: reason)
    }
    return 0
}

@_cdecl("hex_cohere_metal_load")
public func hexCohereMetalLoad(
    _ folderUtf8: UnsafePointer<CChar>?,
    _ errorOutput: UnsafeMutablePointer<UnsafeMutablePointer<CChar>?>?
) -> UnsafeMutableRawPointer? {
    errorOutput?.pointee = nil
    guard let folderUtf8 else {
        writeError(BridgeError("Model folder path is NULL"), to: errorOutput)
        return nil
    }
    let folderPath = String(cString: folderUtf8)
    guard !folderPath.isEmpty else {
        writeError(BridgeError("Model folder path is empty"), to: errorOutput)
        return nil
    }
    let folderURL = URL(fileURLWithPath: folderPath, isDirectory: true)
    return cohereQueue.sync {
        autoreleasepool {
            do {
                var preDetok: Detokenizer? = nil
                var detokErr: Error? = nil
                let detokGroup = DispatchGroup()
                let overlapDetok = ProcessInfo.processInfo.environment["SW_FASTLOAD"] != "0"
                if overlapDetok {
                    detokGroup.enter()
                    DispatchQueue.global(qos: .userInitiated).async {
                        defer { detokGroup.leave() }
                        do { preDetok = try Detokenizer(folder: folderURL) } catch { detokErr = error }
                    }
                }
                let gpu = try cohereState.sharedGPU()
                if overlapDetok {
                    detokGroup.wait()
                    if let err = detokErr { throw err }
                }
                let engine = try Engine(folder: folderURL, decoderPrecision: .int4, gpu: gpu, detok: preDetok)
                // The bridge accepts only the two pinned packs. A renamed
                // Nano or all-q8 export must never stand in for mixed Full.
                let full = folderURL.lastPathComponent == "cohere-metal-full-q8q4-head-q8"
                let modelName = full ? "CohereLabs/cohere-transcribe-2.0" : "CohereLabs/cohere-transcribe-2.0-nano"
                guard engine.model.config.model == modelName,
                      engine.model.buffer.length == (full ? 2_155_970_560 : 484_884_480),
                      engine.model.config.mel.max_clip_s == 35 else {
                    throw EngineError.badModel("expected the pinned Cohere Metal model bundle")
                }
                // keepWarm decodes English in clean mode. Model.check validates
                // the prompts present, but does not require that pair.
                guard engine.model.config.prompts["en"]?[Engine.Mode.clean.rawValue] != nil else {
                    throw EngineError.badModel("missing English clean prompt")
                }
                let handle = Unmanaged.passRetained(engine).toOpaque()
                cohereState.register(engine, warmAtLoad: ProcessInfo.processInfo.environment["SW_KEEPWARM"] == "1")
                return handle
            } catch {
                writeError(error, to: errorOutput)
                return nil
            }
        }
    }
}

@_cdecl("hex_cohere_metal_transcribe")
public func hexCohereMetalTranscribe(
    _ engineHandle: UnsafeMutableRawPointer?,
    _ samples: UnsafePointer<Float>?,
    _ count: UInt,
    _ language: UnsafePointer<CChar>?,
    _ errorOutput: UnsafeMutablePointer<UnsafeMutablePointer<CChar>?>?
) -> UnsafeMutablePointer<CChar>? {
    hexCohereMetalTranscribeCancellable(engineHandle, samples, count, language, nil, nil, errorOutput)
}

// The C entry point above stays available to the standalone tools. Blood can
// also lend a draft's cancellation token for the duration of this call.
@_cdecl("hex_cohere_metal_transcribe_cancellable")
public func hexCohereMetalTranscribeCancellable(
    _ engineHandle: UnsafeMutableRawPointer?,
    _ samples: UnsafePointer<Float>?,
    _ count: UInt,
    _ language: UnsafePointer<CChar>?,
    _ token: UnsafeRawPointer?,
    _ cancelled: (@convention(c) (UnsafeRawPointer) -> Int32)?,
    _ errorOutput: UnsafeMutablePointer<UnsafeMutablePointer<CChar>?>?
) -> UnsafeMutablePointer<CChar>? {
    errorOutput?.pointee = nil
    guard let engineHandle else {
        writeError(BridgeError("Cohere Metal engine handle is NULL"), to: errorOutput)
        return nil
    }
    guard let sampleCount = Int(exactly: count) else {
        writeError(BridgeError("Sample count exceeds maximum supported length"), to: errorOutput)
        return nil
    }
    if sampleCount > 0 && samples == nil {
        writeError(BridgeError("Audio samples pointer is NULL"), to: errorOutput)
        return nil
    }

    let lang: String
    if let language {
        let raw = String(cString: language).trimmingCharacters(in: .whitespacesAndNewlines)
        lang = raw.isEmpty ? "en" : raw
    } else {
        lang = "en"
    }

    return cohereQueue.sync {
        autoreleasepool {
            let engine = Unmanaged<Engine>.fromOpaque(engineHandle).takeUnretainedValue()
            // The serial queue owns the callback and borrows `samples` only for the
            // duration of this synchronous call (direct copy into Metal `audioBuf`).
            if let token, let cancelled {
                engine.draftCancelled = { cancelled(token) != 0 }
            }
            defer { engine.draftCancelled = nil }
            do {
                let text: String
                if sampleCount == 0 {
                    text = ""
                } else {
                    let buf = UnsafeBufferPointer(start: samples!, count: sampleCount)
                    (text, _) = try engine.transcribeBuffer(buf, mode: .clean, language: lang)
                }
                let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
                return strdup(trimmed)
            } catch {
                writeError(error, to: errorOutput)
                return nil
            }
        }
    }
}

@_cdecl("hex_cohere_metal_keep_warm_async")
public func hexCohereMetalKeepWarmAsync() -> Int32 {
    cohereState.tryKeepWarm() ? 1 : 0
}

@_cdecl("hex_cohere_metal_release")
public func hexCohereMetalRelease(_ engineHandle: UnsafeMutableRawPointer?) {
    guard let engineHandle else { return }
    cohereQueue.sync {
        autoreleasepool {
            let engine = Unmanaged<Engine>.fromOpaque(engineHandle).takeRetainedValue()
            cohereState.clearCurrentIfMatches(engine)
        }
    }
}

@_cdecl("hex_cohere_metal_free_string")
public func hexCohereMetalFreeString(_ string: UnsafeMutablePointer<CChar>?) {
    free(string)
}
