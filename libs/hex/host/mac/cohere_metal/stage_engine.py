"""Port of the checked CohereMetal overrides (tiles, drafts, fastload, archive, residency, prefetch)."""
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


def _replace(source, before, after, label):
    if source.count(before) != 1:
        raise SystemExit(f"Review cohere-metal override ({label}): {before[:80]}")
    return source.replace(before, after)


def stage_gpu(source):
    source = _replace(
        source,
        "import Foundation\n",
        "import CommonCrypto\nimport Foundation\n",
        "GPU.import",
    )
    source = _replace(
        source,
        "    let library: MTLLibrary\n    private var pipelines: [String: MTLComputePipelineState] = [:]",
        "    let library: MTLLibrary\n"
        "    private let lock = NSLock()\n"
        "    private var pipelines: [String: MTLComputePipelineState] = [:]\n"
        "    private let binaryArchive: MTLBinaryArchive?\n"
        "    private let archiveURL: URL?\n"
        "    private var archiveDirty = false\n\n"
        "    static func cacheDirectory() -> URL {\n"
        "        if let xdg = ProcessInfo.processInfo.environment[\"XDG_CACHE_HOME\"], !xdg.isEmpty {\n"
        "            let u = URL(fileURLWithPath: xdg, isDirectory: true).appendingPathComponent(\"hex-cohere-metal\", isDirectory: true)\n"
        "            try? FileManager.default.createDirectory(at: u, withIntermediateDirectories: true)\n"
        "            return u\n"
        "        }\n"
        "        if let base = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first {\n"
        "            let u = base.appendingPathComponent(\"com.shandyj.hex-metal.blood\", isDirectory: true)\n"
        "            try? FileManager.default.createDirectory(at: u, withIntermediateDirectories: true)\n"
        "            return u\n"
        "        }\n"
        "        return FileManager.default.temporaryDirectory\n"
        "    }",
        "GPU.fields",
    )
    source = _replace(
        source,
        "        library = try device.makeLibrary(source: String(contentsOf: url, encoding: .utf8), options: Self.metal4Options())",
        "        let sourceData = try Data(contentsOf: url)\n"
        "        guard let sourceStr = String(data: sourceData, encoding: .utf8) else { throw EngineError.missingKernels }\n"
        "        library = try device.makeLibrary(source: sourceStr, options: Self.metal4Options())\n"
        "        if ProcessInfo.processInfo.environment[\"SW_BINARY_ARCHIVE\"] != \"0\" {\n"
        "            var digest = [UInt8](repeating: 0, count: Int(CC_SHA256_DIGEST_LENGTH))\n"
        "            sourceData.withUnsafeBytes { _ = CC_SHA256($0.baseAddress, CC_LONG(sourceData.count), &digest) }\n"
        "            let hashPrefix = digest.prefix(8).map { String(format: \"%02x\", $0) }.joined()\n"
        "            let aURL: URL\n"
        "            if let custom = ProcessInfo.processInfo.environment[\"SW_BINARY_ARCHIVE_PATH\"], !custom.isEmpty {\n"
        "                aURL = URL(fileURLWithPath: custom)\n"
        "            } else {\n"
        "                aURL = Self.cacheDirectory().appendingPathComponent(\"cohere_metal_arch_\\(hashPrefix).metalarchive\")\n"
        "            }\n"
        "            self.archiveURL = aURL\n"
        "            let desc = MTLBinaryArchiveDescriptor()\n"
        "            if FileManager.default.fileExists(atPath: aURL.path) {\n"
        "                desc.url = aURL\n"
        "                if let loaded = try? device.makeBinaryArchive(descriptor: desc) {\n"
        "                    self.binaryArchive = loaded\n"
        "                } else {\n"
        "                    desc.url = nil\n"
        "                    self.binaryArchive = try? device.makeBinaryArchive(descriptor: desc)\n"
        "                }\n"
        "            } else {\n"
        "                self.binaryArchive = try? device.makeBinaryArchive(descriptor: desc)\n"
        "            }\n"
        "        } else {\n"
        "            self.archiveURL = nil\n"
        "            self.binaryArchive = nil\n"
        "        }",
        "GPU.init",
    )
    source = _replace(
        source,
        "        if let cached = pipelines[key] { return cached }",
        "        if let cached = lock.withLock({ pipelines[key] }) { return cached }",
        "GPU.pipeline.cache",
    )
    source = _replace(
        source,
        "        let state = try device.makeComputePipelineState(function: function)\n"
        "        pipelines[key] = state\n"
        "        return state",
        "        let state: MTLComputePipelineState\n"
        "        if let archive = binaryArchive {\n"
        "            let desc = MTLComputePipelineDescriptor()\n"
        "            desc.computeFunction = function\n"
        "            desc.binaryArchives = [archive]\n"
        "            if let fast = try? device.makeComputePipelineState(descriptor: desc, options: .failOnBinaryArchiveMiss, reflection: nil) {\n"
        "                state = fast\n"
        "            } else {\n"
        "                state = try device.makeComputePipelineState(descriptor: desc, options: [], reflection: nil)\n"
        "                lock.withLock {\n"
        "                    try? archive.addComputePipelineFunctions(descriptor: desc)\n"
        "                    archiveDirty = true\n"
        "                }\n"
        "            }\n"
        "        } else {\n"
        "            state = try device.makeComputePipelineState(function: function)\n"
        "        }\n"
        "        lock.withLock { pipelines[key] = state }\n"
        "        return state\n"
        "    }\n\n"
        "    /// Atomically persist newly compiled pipelines into the binary archive in background.\n"
        "    func flushArchive() {\n"
        "        guard let archive = binaryArchive, let url = archiveURL else { return }\n"
        "        let shouldWrite = lock.withLock { () -> Bool in\n"
        "            guard archiveDirty else { return false }\n"
        "            archiveDirty = false\n"
        "            return true\n"
        "        }\n"
        "        guard shouldWrite else { return }\n"
        "        DispatchQueue.global(qos: .utility).async { [weak self] in\n"
        "            guard let self else { return }\n"
        "            let tmp = url.appendingPathExtension(\"tmp.\\(getpid())\")\n"
        "            self.lock.withLock { try? archive.serialize(to: tmp) }\n"
        "            if FileManager.default.fileExists(atPath: tmp.path) {\n"
        "                _ = rename(tmp.path, url.path)\n"
        "            }\n"
        "        }",
        "GPU.pipeline.archive",
    )
    return source


def stage_model(source):
    source = _replace(
        source,
        "import Foundation\n",
        "import CommonCrypto\nimport Foundation\n",
        "Model.import",
    )
    source = _replace(
        source,
        "    public let folder: URL\n",
        "    public let folder: URL\n"
        "    let indexSHA256: Data\n"
        "    let weightsLength: Int\n\n"
        "    private let residencyLock = NSLock()\n"
        "    private var residency: MTLResidencySet?\n"
        "    private var residencyTimer: DispatchSourceTimer?\n"
        "    private var residencyActive = false\n"
        "    private var residencyTouchedNs: UInt64 = 0\n\n"
        "    private let prefetchLock = NSLock()\n"
        "    private var prefetchCancelled = false\n"
        "    private var prefetchActive = false\n"
        "    private let prefetchGroup = DispatchGroup()\n"
        "    private let weightsPath: String\n\n"
        "    private static let residencyQueue = DispatchQueue(label: \"cohere-metal.residency\", qos: .utility)\n"
        "    private static let prefetchQueue = DispatchQueue(label: \"cohere-metal.prefetch\", qos: .utility)\n"
        "    private static let residencyDebounceNs: UInt64 = 250 * 1_000_000\n"
        "    private static let residencyIdleTimeoutNs: UInt64 = 120 * 1_000_000_000\n",
        "Model.fields",
    )
    source = _replace(
        source,
        "        let weightsURL = folder.appendingPathComponent(\"weights.bin\")\n"
        "        guard FileManager.default.fileExists(atPath: indexURL.path) else { throw EngineError.missingModel(folder.path) }\n"
        "        let index = try JSONDecoder().decode(Index.self, from: Data(contentsOf: indexURL))",
        "        let weightsURL = folder.appendingPathComponent(\"weights.bin\")\n"
        "        self.weightsPath = weightsURL.path\n"
        "        guard FileManager.default.fileExists(atPath: indexURL.path) else { throw EngineError.missingModel(folder.path) }\n"
        "        let indexData = try Data(contentsOf: indexURL)\n"
        "        var sha = [UInt8](repeating: 0, count: Int(CC_SHA256_DIGEST_LENGTH))\n"
        "        indexData.withUnsafeBytes { _ = CC_SHA256($0.baseAddress, CC_LONG(indexData.count), &sha) }\n"
        "        self.indexSHA256 = Data(sha)\n"
        "        let index = try JSONDecoder().decode(Index.self, from: indexData)",
        "Model.indexSHA",
    )
    source = _replace(
        source,
        "        guard length % Int(getpagesize()) == 0 else { throw EngineError.badModel(\"weights.bin is not page-aligned in size\") }\n"
        "        try Model.check(config: config, entries: entries, fileLength: length)",
        "        guard length % Int(getpagesize()) == 0 else { throw EngineError.badModel(\"weights.bin is not page-aligned in size\") }\n"
        "        self.weightsLength = length\n"
        "        try Model.check(config: config, entries: entries, fileLength: length)",
        "Model.weightsLength",
    )
    source = _replace(
        source,
        "        self.buffer = buffer\n    }\n",
        "        self.buffer = buffer\n    }\n\n"
        "    deinit {\n"
        "        prefetchLock.withLock { prefetchCancelled = true }\n"
        "        prefetchGroup.wait()\n"
        "        residencyLock.withLock {\n"
        "            residencyTimer?.cancel()\n"
        "            residencyTimer = nil\n"
        "            if let r = residency {\n"
        "                if residencyActive { r.endResidency() }\n"
        "                r.removeAllAllocations()\n"
        "                r.commit()\n"
        "                residency = nil\n"
        "                residencyActive = false\n"
        "            }\n"
        "        }\n"
        "    }\n\n"
        "    private func residencyAllowed() -> Bool {\n"
        "        let dev = buffer.device\n"
        "        let limit = dev.recommendedMaxWorkingSetSize\n"
        "        guard limit > 0 else { return false }\n"
        "        if UInt64(buffer.length) > limit / 4 { return false }\n"
        "        if UInt64(dev.currentAllocatedSize) > limit / 2 { return false }\n"
        "        return true\n"
        "    }\n\n"
        "    /// Bounded Metal residency for the mapped weight file (<=25% working set, 120s idle timeout).\n"
        "    func touchResidency(force: Bool = false) {\n"
        "        guard ProcessInfo.processInfo.environment[\"SW_RESIDENCY\"] != \"0\" else { return }\n"
        "        let now = clock_gettime_nsec_np(CLOCK_UPTIME_RAW)\n"
        "        residencyLock.lock()\n"
        "        defer { residencyLock.unlock() }\n"
        "        if !force && residencyTouchedNs != 0 && now >= residencyTouchedNs && (now - residencyTouchedNs) < Self.residencyDebounceNs {\n"
        "            return\n"
        "        }\n"
        "        guard residencyAllowed() else { return }\n"
        "        if residency == nil {\n"
        "            let desc = MTLResidencySetDescriptor()\n"
        "            desc.initialCapacity = 1\n"
        "            guard let r = try? buffer.device.makeResidencySet(descriptor: desc) else { return }\n"
        "            r.addAllocation(buffer)\n"
        "            r.commit()\n"
        "            residency = r\n"
        "        }\n"
        "        residency?.requestResidency()\n"
        "        residencyActive = true\n"
        "        residencyTouchedNs = now\n"
        "        if residencyTimer == nil {\n"
        "            let timer = DispatchSource.makeTimerSource(queue: Self.residencyQueue)\n"
        "            timer.schedule(deadline: .now() + .seconds(1), repeating: .seconds(1), leeway: .milliseconds(100))\n"
        "            timer.setEventHandler { [weak self] in\n"
        "                guard let self else { return }\n"
        "                self.residencyTick()\n"
        "            }\n"
        "            residencyTimer = timer\n"
        "            timer.resume()\n"
        "        }\n"
        "    }\n\n"
        "    private func residencyTick() {\n"
        "        let now = clock_gettime_nsec_np(CLOCK_UPTIME_RAW)\n"
        "        residencyLock.lock()\n"
        "        defer { residencyLock.unlock() }\n"
        "        guard let r = residency, residencyActive else {\n"
        "            residencyTimer?.cancel()\n"
        "            residencyTimer = nil\n"
        "            return\n"
        "        }\n"
        "        if !residencyAllowed() || residencyTouchedNs == 0 || (now >= residencyTouchedNs && (now - residencyTouchedNs) >= Self.residencyIdleTimeoutNs) {\n"
        "            r.endResidency()\n"
        "            residencyActive = false\n"
        "            residencyTouchedNs = 0\n"
        "            residencyTimer?.cancel()\n"
        "            residencyTimer = nil\n"
        "        } else {\n"
        "            r.requestResidency()\n"
        "        }\n"
        "    }\n\n"
        "    /// Stop any in-flight background prefetch before GPU submission so concurrent madvise never inflates footprint.\n"
        "    func stopPrefetchIfRunning() {\n"
        "        let active = prefetchLock.withLock { () -> Bool in\n"
        "            if !prefetchActive { return false }\n"
        "            prefetchCancelled = true\n"
        "            return true\n"
        "        }\n"
        "        if active { prefetchGroup.wait() }\n"
        "    }\n\n"
        "    /// Cancellable 16 MiB-chunked background F_RDADVISE + MADV_WILLNEED + async MTLResidencySet warmup.\n"
        "    func startPrefetch() {\n"
        "        let mode = ProcessInfo.processInfo.environment[\"SW_PREFETCH\"] ?? \"advise\"\n"
        "        guard mode != \"0\" else { return }\n"
        "        let doTouch = (mode != \"advise\")\n"
        "        let doResidency = ProcessInfo.processInfo.environment[\"SW_RESIDENCY\"] != \"0\"\n"
        "        let basePtr = buffer.contents()\n"
        "        let totalLen = weightsLength\n"
        "        let path = weightsPath\n"
        "        let page = Int(getpagesize())\n"
        "        let grp = prefetchGroup\n"
        "        prefetchLock.withLock { prefetchActive = true }\n"
        "        grp.enter()\n"
        "        Self.prefetchQueue.async { [weak self] in\n"
        "            defer {\n"
        "                self?.prefetchLock.withLock { self?.prefetchActive = false }\n"
        "                grp.leave()\n"
        "            }\n"
        "            let fd = open(path, O_RDONLY)\n"
        "            defer { if fd >= 0 { close(fd) } }\n"
        "            let chunkSize = 16 * 1024 * 1024\n"
        "            var off = 0\n"
        "            var sink: UInt8 = 0\n"
        "            var cancelled = false\n"
        "            while off < totalLen {\n"
        "                guard let s = self else { cancelled = true; break }\n"
        "                if s.prefetchLock.withLock({ s.prefetchCancelled }) { cancelled = true; break }\n"
        "                let n = min(chunkSize, totalLen - off)\n"
        "                if fd >= 0 {\n"
        "                    var rad = radvisory(ra_offset: off_t(off), ra_count: Int32(n))\n"
        "                    _ = fcntl(fd, F_RDADVISE, &rad)\n"
        "                }\n"
        "                _ = madvise(basePtr.advanced(by: off), n, MADV_WILLNEED)\n"
        "                if doTouch {\n"
        "                    var p = off\n"
        "                    let end = off + n\n"
        "                    while p < end {\n"
        "                        sink &+= basePtr.load(fromByteOffset: p, as: UInt8.self)\n"
        "                        p += page\n"
        "                    }\n"
        "                }\n"
        "                off += n\n"
        "            }\n"
        "            if !cancelled && doResidency, let s = self, !s.prefetchLock.withLock({ s.prefetchCancelled }) {\n"
        "                s.touchResidency(force: true)\n"
        "            }\n"
        "            if sink == 255 && totalLen == 0 { fputs(\"\", stderr) }\n"
        "        }\n"
        "    }\n",
        "Model.methods",
    )
    return source


def stage_tokenizer(source):
    return _replace(source, "final class Detokenizer {", "public final class Detokenizer {", "Tokenizer.public")


def stage_engine(source):
    def replace(before, after, label="Engine"):
        nonlocal source
        source = _replace(source, before, after, label)

    replace(
        "    let encCosSin, decCosSin: MTLBuffer\n",
        "    let encCosSin, decCosSin: MTLBuffer\n"
        "    let melTwOff, melBinRangeOff, crossKNWOff, encCosSinOff, decCosSinOff: Int\n"
        "    private let fastloadBuf: MTLBuffer?\n"
        "    private let initInt4: Set<Role>\n"
        "    private let initRows: [Role: Int]\n"
        "    private let initSubConv0WOff, initSubDw1WOff, initSubDw2WOff: Int\n"
        "    private let initEncDwWOffs: [Int]\n"
        "    private var pipelinesReady = false\n",
        "Engine.fields",
    )

    # Reuse a cached GPU + optional parallel preloaded Detokenizer across reloads/swaps.
    replace(
        "    public convenience init(folder: URL = Model.defaultFolder, decoderPrecision: DecoderPrecision,\n"
        "                            encoder: EncoderBackend = .gpu) throws {\n"
        "        try self.init(folder: folder, int4: decoderPrecision.int4Roles, encoder: encoder)\n"
        "    }\n\n"
        "    public init(folder: URL = Model.defaultFolder, int4: Set<Role> = Set(Role.allCases), rows: [Role: Int] = [:],\n"
        "                encoder: EncoderBackend = .gpu) throws {\n"
        "        gpu = try GPU()",
        "    public convenience init(folder: URL = Model.defaultFolder, decoderPrecision: DecoderPrecision,\n"
        "                            encoder: EncoderBackend = .gpu, gpu: GPU? = nil, detok: Detokenizer? = nil) throws {\n"
        "        try self.init(folder: folder, int4: decoderPrecision.int4Roles, encoder: encoder, gpu: gpu, detok: detok)\n"
        "    }\n\n"
        "    public init(folder: URL = Model.defaultFolder, int4: Set<Role> = Set(Role.allCases), rows: [Role: Int] = [:],\n"
        "                encoder: EncoderBackend = .gpu, gpu sharedGPU: GPU? = nil, detok preloadedDetok: Detokenizer? = nil) throws {\n"
        "        gpu = try sharedGPU ?? GPU()",
        "Engine.init.sig",
    )

    replace(
        "        model = try Model(device: gpu.device, folder: folder)\n"
        "        cfg = model.config\n"
        "        guard encoder != .neuralEngine || cfg.encoder.dim == 768 else {\n"
        "            throw EngineError.badModel(\"the Neural Engine encoder supports Nano only; use the GPU for the 2.15B model\")\n"
        "        }\n"
        "        neural = encoder == .neuralEngine ? try NeuralEncoder(folder: folder) : nil\n"
        "        detok = try Detokenizer(folder: folder)",
        "        model = try Model(device: gpu.device, folder: folder)\n"
        "        let useFastLoad = ProcessInfo.processInfo.environment[\"SW_FASTLOAD\"] != \"0\"\n"
        "        let useLazyPSO = ProcessInfo.processInfo.environment[\"SW_LAZY_PSO\"] != \"0\"\n"
        "        model.startPrefetch()\n"
        "        if !useFastLoad {\n"
        "            prefetchWeights(model.buffer, on: gpu.queue)\n"
        "        }\n"
        "        cfg = model.config\n"
        "        guard encoder != .neuralEngine || cfg.encoder.dim == 768 else {\n"
        "            throw EngineError.badModel(\"the Neural Engine encoder supports Nano only; use the GPU for the 2.15B model\")\n"
        "        }\n"
        "        neural = encoder == .neuralEngine ? try NeuralEncoder(folder: folder) : nil\n"
        "        detok = try preloadedDetok ?? Detokenizer(folder: folder)",
        "Engine.init.prefetch",
    )

    old_tables = """        // 512-point real FFT twiddles W_512^k for k in 0..<256, plus sparse [kStart, kEnd) per mel bin
        let nFft = cfg.mel.n_fft, nb = nFft / 2 + 1
        var tw = [SIMD2<Float>](repeating: .zero, count: nFft / 2)
        for k in 0..<(nFft / 2) {
            let a = -2.0 * Double.pi * Double(k) / Double(nFft)
            tw[k] = SIMD2<Float>(Float(cos(a)), Float(sin(a)))
        }
        melTw = device.makeBuffer(bytes: tw, length: tw.count * 8)!
        let filters = model.floats("mel.filters")
        var binRanges = [SIMD2<Int32>](repeating: .zero, count: cfg.mel.bins)
        for b in 0..<cfg.mel.bins {
            var lo = nb, hi = 0
            for k in 0..<nb where filters[b * nb + k] != 0 {
                if k < lo { lo = k }
                hi = k + 1
            }
            binRanges[b] = lo < hi ? SIMD2<Int32>(Int32(lo), Int32(hi)) : .zero
        }
        melBinRange = device.makeBuffer(bytes: binRanges, length: binRanges.count * 8)!

        // Transpose depthwise/conv0 weights from [C][9] to [9][C] for coalesced GPU loads.
        let modelRef = model
        var convWeights: [Float] = []
        func appendTransposed(_ name: String, channels: Int) -> Int {
            let off = convWeights.count * 4
            let src = modelRef.floats(name)
            convWeights.reserveCapacity(convWeights.count + 9 * channels)
            for k in 0..<9 {
                for c in 0..<channels { convWeights.append(src[c * 9 + k]) }
            }
            return off
        }
        let subConv0WOff = appendTransposed("sub.conv0.w", channels: 256)
        let subDw1WOff = appendTransposed("sub.dw1.w", channels: 256)
        let subDw2WOff = appendTransposed("sub.dw2.w", channels: 256)
        let encDwWOffs = (0..<cfg.encoder.layers).map { appendTransposed("enc.\\($0).conv.dw.w", channels: D) }
        convW = device.makeBuffer(bytes: convWeights, length: convWeights.count * 4)!"""

    new_tables = """        // Zero-copy mmap of fastload sidecar (from bundle or app Caches), validated by weights length + index SHA-256.
        struct FastloadMapped {
            let buf: MTLBuffer
            let melTwOff, melBinOff, crossKNWOff, encCosSinOff, decCosSinOff, convWOff: Int
        }
        let shaPrefix = model.indexSHA256.prefix(8).map { String(format: "%02x", $0) }.joined()
        let cacheFastloadURL = GPU.cacheDirectory().appendingPathComponent("fastload_\\(model.weightsLength)_\\(shaPrefix).bin")
        let nFft = cfg.mel.n_fft, nb = nFft / 2 + 1
        let melTwBytes = (nFft / 2) * 8
        let melBinBytes = cfg.mel.bins * 8
        let crossKNWBytes = L * cfg.decoder.head_dim * 4
        let encCSBytes = (maxT3 + 8) * (D / cfg.encoder.heads / 2) * 8
        let decCSBytes = (maxLen + 8) * (cfg.decoder.head_dim / 2) * 8
        let convWBytes = (3 * 256 + cfg.encoder.layers * D) * 9 * 4
        var mappedFL: FastloadMapped? = nil
        if useFastLoad {
            let candidates = [folder.appendingPathComponent("fastload.bin"), cacheFastloadURL]
            let page = Int(getpagesize())
            for flURL in candidates where mappedFL == nil {
                let fd = open(flURL.path, O_RDONLY)
                guard fd >= 0 else { continue }
                defer { close(fd) }
                var st = stat()
                guard fstat(fd, &st) == 0, let flLen = Int(exactly: st.st_size), flLen >= 96, flLen % page == 0 else { continue }
                guard let ptr = mmap(nil, flLen, PROT_READ, MAP_PRIVATE, fd, 0), ptr != MAP_FAILED else { continue }
                let magicOK = memcmp(ptr, "COHFL001", 8) == 0
                let wLen = ptr.load(fromByteOffset: 8, as: UInt64.self)
                let shaOK = model.indexSHA256.withUnsafeBytes { $0.count == 32 && memcmp(ptr.advanced(by: 16), $0.baseAddress!, 32) == 0 }
                let mTw = Int(ptr.load(fromByteOffset: 48, as: UInt32.self))
                let mBin = Int(ptr.load(fromByteOffset: 52, as: UInt32.self))
                let cK = Int(ptr.load(fromByteOffset: 56, as: UInt32.self))
                let eCS = Int(ptr.load(fromByteOffset: 60, as: UInt32.self))
                let dCS = Int(ptr.load(fromByteOffset: 64, as: UInt32.self))
                let cW = Int(ptr.load(fromByteOffset: 68, as: UInt32.self))
                let boundsOK = mTw >= 96 && mTw + melTwBytes <= flLen
                    && mBin >= 96 && mBin + melBinBytes <= flLen
                    && cK >= 96 && cK + crossKNWBytes <= flLen
                    && eCS >= 96 && eCS + encCSBytes <= flLen
                    && dCS >= 96 && dCS + decCSBytes <= flLen
                    && cW >= 96 && cW + convWBytes <= flLen
                if magicOK && wLen == UInt64(model.weightsLength) && shaOK && boundsOK,
                   let flBuf = device.makeBuffer(bytesNoCopy: ptr, length: flLen, options: .storageModeShared,
                                                 deallocator: { p, l in munmap(p, l) }) {
                    mappedFL = FastloadMapped(buf: flBuf, melTwOff: mTw, melBinOff: mBin,
                                              crossKNWOff: cK, encCosSinOff: eCS, decCosSinOff: dCS, convWOff: cW)
                } else {
                    munmap(ptr, flLen)
                }
            }
        }

        let subConv0WOff: Int
        let subDw1WOff: Int
        let subDw2WOff: Int
        let encDwWOffs: [Int]
        if let fl = mappedFL {
            fastloadBuf = fl.buf
            melTw = fl.buf; melTwOff = fl.melTwOff
            melBinRange = fl.buf; melBinRangeOff = fl.melBinOff
            crossKNW = fl.buf; crossKNWOff = fl.crossKNWOff
            encCosSin = fl.buf; encCosSinOff = fl.encCosSinOff
            decCosSin = fl.buf; decCosSinOff = fl.decCosSinOff
            convW = fl.buf
            var cur = fl.convWOff
            subConv0WOff = cur; cur += 256 * 9 * 4
            subDw1WOff = cur;   cur += 256 * 9 * 4
            subDw2WOff = cur;   cur += 256 * 9 * 4
            var offs: [Int] = []
            offs.reserveCapacity(cfg.encoder.layers)
            for _ in 0..<cfg.encoder.layers {
                offs.append(cur)
                cur += D * 9 * 4
            }
            encDwWOffs = offs
        } else {
            fastloadBuf = nil
            melTwOff = 0; melBinRangeOff = 0; crossKNWOff = 0; encCosSinOff = 0; decCosSinOff = 0
            var tw = [SIMD2<Float>](repeating: .zero, count: nFft / 2)
            for k in 0..<(nFft / 2) {
                let a = -2.0 * Double.pi * Double(k) / Double(nFft)
                tw[k] = SIMD2<Float>(Float(cos(a)), Float(sin(a)))
            }
            melTw = device.makeBuffer(bytes: tw, length: tw.count * 8)!
            let filters = model.floats("mel.filters")
            var binRanges = [SIMD2<Int32>](repeating: .zero, count: cfg.mel.bins)
            for b in 0..<cfg.mel.bins {
                var lo = nb, hi = 0
                for k in 0..<nb where filters[b * nb + k] != 0 {
                    if k < lo { lo = k }
                    hi = k + 1
                }
                binRanges[b] = lo < hi ? SIMD2<Int32>(Int32(lo), Int32(hi)) : .zero
            }
            melBinRange = device.makeBuffer(bytes: binRanges, length: binRanges.count * 8)!

            let modelRef = model
            var convWeights: [Float] = []
            func appendTransposed(_ name: String, channels: Int) -> Int {
                let off = convWeights.count * 4
                let src = modelRef.floats(name)
                convWeights.reserveCapacity(convWeights.count + 9 * channels)
                for k in 0..<9 {
                    for c in 0..<channels { convWeights.append(src[c * 9 + k]) }
                }
                return off
            }
            subConv0WOff = appendTransposed("sub.conv0.w", channels: 256)
            subDw1WOff = appendTransposed("sub.dw1.w", channels: 256)
            subDw2WOff = appendTransposed("sub.dw2.w", channels: 256)
            encDwWOffs = (0..<cfg.encoder.layers).map { appendTransposed("enc.\\($0).conv.dw.w", channels: D) }
            convW = device.makeBuffer(bytes: convWeights, length: convWeights.count * 4)!

            let cknW = b(crossKNWBytes)
            for i in 0..<L {
                memcpy(cknW.contents().advanced(by: i * cfg.decoder.head_dim * 4),
                       model.buffer.contents().advanced(by: model.offset("dec.\\(i).cross.kn")), cfg.decoder.head_dim * 4)
            }
            crossKNW = cknW

            func ropeTablePacked(_ positions: Int, _ headDim: Int, _ theta: Double) -> ([SIMD2<Float>], MTLBuffer) {
                let half = headDim / 2
                var cs = [SIMD2<Float>](repeating: .zero, count: positions * half)
                for p in 0..<positions {
                    for i in 0..<half {
                        let inv = 1.0 / pow(theta, Double(2 * i) / Double(headDim))
                        let a = Double(p) * Double(Float(inv))
                        cs[p * half + i] = SIMD2<Float>(Float(cos(Double(Float(a)))), Float(sin(Double(Float(a)))))
                    }
                }
                return (cs, device.makeBuffer(bytes: cs, length: cs.count * 8)!)
            }
            let (encCS, encCSBuf) = ropeTablePacked(maxT3 + 8, D / cfg.encoder.heads, cfg.encoder.rope_theta)
            let (decCS, decCSBuf) = ropeTablePacked(maxLen + 8, cfg.decoder.head_dim, cfg.decoder.rope_theta)
            encCosSin = encCSBuf
            decCosSin = decCSBuf

            if useFastLoad {
                let cknCopy = Data(bytes: cknW.contents(), count: crossKNWBytes)
                let wLenVal = UInt64(model.weightsLength)
                let shaCopy = model.indexSHA256
                let outURL = cacheFastloadURL
                DispatchQueue.global(qos: .utility).async {
                    func align64(_ n: Int) -> Int { (n + 63) & ~63 }
                    let page = Int(getpagesize())
                    var data = Data(count: 96)
                    func appendSec(_ raw: Data) -> UInt32 {
                        let pad = align64(data.count) - data.count
                        if pad > 0 { data.append(Data(count: pad)) }
                        let off = UInt32(data.count)
                        data.append(raw)
                        return off
                    }
                    let oTw = appendSec(tw.withUnsafeBytes { Data($0) })
                    let oBin = appendSec(binRanges.withUnsafeBytes { Data($0) })
                    let oCkn = appendSec(cknCopy)
                    let oEnc = appendSec(encCS.withUnsafeBytes { Data($0) })
                    let oDec = appendSec(decCS.withUnsafeBytes { Data($0) })
                    let oConv = appendSec(convWeights.withUnsafeBytes { Data($0) })
                    let rem = data.count % page
                    if rem != 0 { data.append(Data(count: page - rem)) }
                    data.withUnsafeMutableBytes { buf in
                        guard let base = buf.baseAddress else { return }
                        memcpy(base, "COHFL001", 8)
                        var wl = wLenVal.littleEndian
                        memcpy(base.advanced(by: 8), &wl, 8)
                        shaCopy.withUnsafeBytes { s in
                            if let sb = s.baseAddress, s.count == 32 { memcpy(base.advanced(by: 16), sb, 32) }
                        }
                        var offs: [UInt32] = [oTw, oBin, oCkn, oEnc, oDec, oConv].map { $0.littleEndian }
                        memcpy(base.advanced(by: 48), &offs, 24)
                    }
                    let tmp = outURL.appendingPathExtension("tmp.\\(getpid())")
                    if (try? data.write(to: tmp, options: .withoutOverwriting)) != nil {
                        _ = rename(tmp.path, outURL.path)
                    }
                }
            }
        }"""

    replace(old_tables, new_tables, "Engine.tables")

    replace(
        "        let cknW = b(L * cfg.decoder.head_dim * 4)\n"
        "        for i in 0..<L {\n"
        "            memcpy(cknW.contents().advanced(by: i * cfg.decoder.head_dim * 4),\n"
        "                   model.buffer.contents().advanced(by: model.offset(\"dec.\\(i).cross.kn\")), cfg.decoder.head_dim * 4)\n"
        "        }\n"
        "        crossKNW = cknW\n",
        "",
        "Engine.removeOldCknW",
    )

    old_init_tail = """        func ropeTablePacked(_ positions: Int, _ headDim: Int, _ theta: Double) -> MTLBuffer {
            let half = headDim / 2
            var cs = [SIMD2<Float>](repeating: .zero, count: positions * half)
            for p in 0..<positions {
                for i in 0..<half {
                    let inv = 1.0 / pow(theta, Double(2 * i) / Double(headDim))
                    let a = Double(p) * Double(Float(inv))  // torch computes inv_freq in fp32
                    cs[p * half + i] = SIMD2<Float>(Float(cos(Double(Float(a)))), Float(sin(Double(Float(a)))))
                }
            }
            return device.makeBuffer(bytes: cs, length: cs.count * 8)!
        }
        encCosSin = ropeTablePacked(maxT3 + 8, D / cfg.encoder.heads, cfg.encoder.rope_theta)
        decCosSin = ropeTablePacked(maxLen + 8, cfg.decoder.head_dim, cfg.decoder.rope_theta)
        try warmPipelines()
        guard cfg.decoder.dim == 1024 else { throw EngineError.badModel("dec_next expects a decoder width of 1024") }
        guard cfg.prompts.values.allSatisfy({ $0.values.allSatisfy { $0.count <= Engine.maxRows } }) else { throw EngineError.badModel("prompt longer than \\(Engine.maxRows)") }
        encRefs = try resolveEncoder(subConv0W: subConv0WOff, subDw1W: subDw1WOff, subDw2W: subDw2WOff, encDwW: encDwWOffs)
        try quantizeDecoder(int4: int4, rows: rows)
    }"""

    new_init_tail = """        guard cfg.decoder.dim == 1024 else { throw EngineError.badModel("dec_next expects a decoder width of 1024") }
        guard cfg.prompts.values.allSatisfy({ $0.values.allSatisfy { $0.count <= Engine.maxRows } }) else { throw EngineError.badModel("prompt longer than \\(Engine.maxRows)") }
        initInt4 = int4
        initRows = rows
        initSubConv0WOff = subConv0WOff
        initSubDw1WOff = subDw1WOff
        initSubDw2WOff = subDw2WOff
        initEncDwWOffs = encDwWOffs
        int4Roles = int4
        if !useLazyPSO {
            try warmPipelines()
            try ensurePipelines()
        }
    }

    func ensurePipelines() throws {
        guard !pipelinesReady else { return }
        encRefs = try resolveEncoder(subConv0W: initSubConv0WOff, subDw1W: initSubDw1WOff,
                                     subDw2W: initSubDw2WOff, encDwW: initEncDwWOffs)
        try quantizeDecoder(int4: initInt4, rows: initRows)
        pipelinesReady = true
    }"""

    replace(old_init_tail, new_init_tail, "Engine.init.tail")

    old_gemm_mat = """    struct GemmMat {
        let wBuf: MTLBuffer, w: Int, b: Int, s: Int  // s >= 0 when weights are int8 (per-row fp32 scales at offset s)
        let fullM5: Bool
        let opXS, opS, opM, opML, opL, opXL: GemmOp

        func pick(_ M: Int) -> GemmOp {
            // The 2.15B projections on M5 Pro change winners at multiples of 16.
            if fullM5 {
                if M <= 48 { return opXS }
                if M <= 64 { return opS }
                if M <= 80 { return opM }
                if M <= 96 { return opML }
                if M <= 128 { return opL }
                return opXL
            }
            if M <= 50 { return opXS }
            if M <= 110 { return opS }
            if M <= 190 { return opM }
            if M <= 250 { return opML }
            if M <= 2000 { return opL }
            return opXL
        }
    }"""

    new_gemm_mat = """    /// Lazily resolves each M-bucket pipeline on first use, shared across all layers with the same shape.
    final class GemmBucketCache {
        let gpu: GPU
        let isQ8: Bool
        let hasBias: Bool
        let N: Int, K: Int
        let epi: Epi
        let fullM5: Bool
        let samples: [Int]
        private var ops: [GemmOp?] = [nil, nil, nil, nil, nil, nil]

        init(gpu: GPU, isQ8: Bool, hasBias: Bool, N: Int, K: Int, epi: Epi, fullM5: Bool, samples: [Int]) {
            self.gpu = gpu; self.isQ8 = isQ8; self.hasBias = hasBias
            self.N = N; self.K = K; self.epi = epi; self.fullM5 = fullM5; self.samples = samples
        }

        func pick(_ M: Int) -> GemmOp {
            let idx: Int
            if fullM5 {
                if M <= 48 { idx = 0 }
                else if M <= 64 { idx = 1 }
                else if M <= 80 { idx = 2 }
                else if M <= 96 { idx = 3 }
                else if M <= 128 { idx = 4 }
                else { idx = 5 }
            } else {
                if M <= 50 { idx = 0 }
                else if M <= 110 { idx = 1 }
                else if M <= 190 { idx = 2 }
                else if M <= 250 { idx = 3 }
                else if M <= 2000 { idx = 4 }
                else { idx = 5 }
            }
            if let existing = ops[idx] { return existing }
            let sampleM = samples[idx]
            let prefix = isQ8 ? "gemm_q8" : "gemm"
            let paired = epi == .swiglu || epi == .glu
            let op: GemmOp
            if let sk = Engine.gemmSplitK(profile: gpu.profile, isQ8: isQ8, M: sampleM, N: N, K: K, epi: epi) {
                let pSplit = try! gpu.pipeline("\\(prefix)_splitk\\(sk.sk)_\\(sk.tm)x\\(sk.tn)_\\(sk.sgs)", ints: [0: epi.rawValue], bools: [1: hasBias])
                let pRed = try! gpu.pipeline("gemm_splitk\\(sk.sk)_reduce", ints: [0: epi.rawValue], bools: [1: hasBias, 8: isQ8])
                op = .splitK(split: pSplit, reduce: pRed, tm: sk.tm, tn: sk.tn, sgs: sk.sgs, sk: sk.sk)
            } else {
                let t = Engine.gemmTile(profile: gpu.profile, isQ8: isQ8, M: sampleM, N: N, K: K, paired: paired)
                let p = try! gpu.pipeline("\\(prefix)_\\(t.0)x\\(t.1)_\\(t.2)", ints: [0: epi.rawValue], bools: [1: hasBias])
                op = .single(p, tm: t.0, tn: t.1, sgs: t.2)
            }
            ops[idx] = op
            return op
        }
    }

    struct GemmMat {
        let wBuf: MTLBuffer, w: Int, b: Int, s: Int  // s >= 0 when weights are int8 (per-row fp32 scales at offset s)
        let cache: GemmBucketCache
        func pick(_ M: Int) -> GemmOp { cache.pick(M) }
    }"""

    replace(old_gemm_mat, new_gemm_mat, "Engine.GemmMat")

    old_gmat = """        let samples = gemmSamples
        func gmat(_ wt: String, copy: MTLBuffer? = nil, _ bias: String?, N: Int, K: Int, epi: Epi) throws -> GemmMat {
            let paired = epi == .swiglu || epi == .glu
            let hasBias = bias != nil
            let isQ8 = model.entries[wt]?.dtype == "i8"
            let scaleOff = isQ8 ? model.offset(wt + ".s") : -1
            let prefix = isQ8 ? "gemm_q8" : "gemm"
            func makeOp(_ M: Int) throws -> GemmOp {
                if let sk = Engine.gemmSplitK(profile: gpu.profile, isQ8: isQ8, M: M, N: N, K: K, epi: epi) {
                    let pSplit = try gpu.pipeline("\\(prefix)_splitk\\(sk.sk)_\\(sk.tm)x\\(sk.tn)_\\(sk.sgs)", ints: [0: epi.rawValue], bools: [1: hasBias])
                    let pRed = try gpu.pipeline("gemm_splitk\\(sk.sk)_reduce", ints: [0: epi.rawValue], bools: [1: hasBias, 8: isQ8])
                    return .splitK(split: pSplit, reduce: pRed, tm: sk.tm, tn: sk.tn, sgs: sk.sgs, sk: sk.sk)
                }
                let t = Engine.gemmTile(profile: gpu.profile, isQ8: isQ8, M: M, N: N, K: K, paired: paired)
                let p = try gpu.pipeline("\\(prefix)_\\(t.0)x\\(t.1)_\\(t.2)", ints: [0: epi.rawValue], bools: [1: hasBias])
                return .single(p, tm: t.0, tn: t.1, sgs: t.2)
            }
            return GemmMat(wBuf: copy ?? model.buffer, w: copy == nil ? model.offset(wt) : 0,
                           b: bias.map { model.offset($0) } ?? 0, s: scaleOff,
                           fullM5: fullM5,
                           opXS: try makeOp(samples[0]), opS: try makeOp(samples[1]), opM: try makeOp(samples[2]),
                           opML: try makeOp(samples[3]), opL: try makeOp(samples[4]), opXL: try makeOp(samples[5]))
        }"""

    new_gmat = """        let samples = gemmSamples
        let lazy = ProcessInfo.processInfo.environment["SW_LAZY_PSO"] != "0"
        var bucketCaches: [String: GemmBucketCache] = [:]
        func gmat(_ wt: String, copy: MTLBuffer? = nil, _ bias: String?, N: Int, K: Int, epi: Epi) throws -> GemmMat {
            let hasBias = bias != nil
            let isQ8 = model.entries[wt]?.dtype == "i8"
            let scaleOff = isQ8 ? model.offset(wt + ".s") : -1
            let key = "\\(N)_\\(K)_\\(epi.rawValue)_\\(hasBias)_\\(isQ8)"
            let cache: GemmBucketCache
            if let existing = bucketCaches[key] {
                cache = existing
            } else {
                cache = GemmBucketCache(gpu: gpu, isQ8: isQ8, hasBias: hasBias, N: N, K: K, epi: epi, fullM5: fullM5, samples: samples)
                if !lazy {
                    for s in samples { _ = cache.pick(s) }
                }
                bucketCaches[key] = cache
            }
            return GemmMat(wBuf: copy ?? model.buffer, w: copy == nil ? model.offset(wt) : 0,
                           b: bias.map { model.offset($0) } ?? 0, s: scaleOff, cache: cache)
        }"""

    replace(old_gmat, new_gmat, "Engine.gmat")

    profiler = "    public var profiler: Profiler?"
    replace(profiler, profiler + "\n    var draftCancelled: (() -> Bool)?", "Engine.draftCancelled")
    replace("through lastCapture: Int? = nil) {",
            "through lastCapture: Int? = nil, from firstLayer: Int = 0) {", "Engine.encodeEncoder.sig")
    sub = "encodeSubsampler(pass, T: T, T1: T1, T2: T2, T3: T3)"
    replace(sub, "if firstLayer == 0 { " + sub + " }", "Engine.encodeSubsampler")
    replace("for i in 0..<count {", "for i in firstLayer..<count {", "Engine.encodeLayers")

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
        try ensurePipelines()
        model.stopPrefetchIfRunning()
        model.touchResidency()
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
        gpu.flushArchive()
        return (detok.decode(d.ids), timing, d.hitCap, d.ids, d.probs)
    }"""

    replace(old_read_tail, new_read_tail, "Engine.readChunk")

    replace(
        "    func encodeForAlignment(_ audio: ArraySlice<Float>, heads: AlignmentHeads, classes: [Int]) throws -> Timing {\n"
        "        var timing = Timing()",
        "    func encodeForAlignment(_ audio: ArraySlice<Float>, heads: AlignmentHeads, classes: [Int]) throws -> Timing {\n"
        "        try ensurePipelines()\n"
        "        model.stopPrefetchIfRunning()\n"
        "        model.touchResidency()\n"
        "        var timing = Timing()",
        "Engine.encodeForAlignment",
    )
    replace("        e.setBuffer(encCosSin, offset: 0, index: 3)",
            "        e.setBuffer(encCosSin, offset: encCosSinOff, index: 3)", "Engine.encCosSinOff")
    replace("        e.setBuffer(melTw, offset: 0, index: 2)\n"
            "        e.setBuffer(model.buffer, offset: encRefs.melFilters, index: 3)\n"
            "        e.setBuffer(melBinRange, offset: 0, index: 4)",
            "        e.setBuffer(melTw, offset: melTwOff, index: 2)\n"
            "        e.setBuffer(model.buffer, offset: encRefs.melFilters, index: 3)\n"
            "        e.setBuffer(melBinRange, offset: melBinRangeOff, index: 4)", "Engine.melOff")
    replace("        e.setBuffer(crossKNW, offset: 0, index: 1)",
            "        e.setBuffer(crossKNW, offset: crossKNWOff, index: 1)", "Engine.crossKNWOff")
    replace("    public func stepCost(steps: Int, S: Int, idle: Bool) throws -> Double {\n",
            "    public func stepCost(steps: Int, S: Int, idle: Bool) throws -> Double {\n        try ensurePipelines()\n",
            "Engine.stepCost")
    replace("                bound.bind(e, decCosSin, offset: 0, index: 3)",
            "                bound.bind(e, decCosSin, offset: decCosSinOff, index: 3)", "Engine.decCosSinOff")
    replace("            if st[1] != 0 { break }",
            "            if st[1] != 0 || draftCancelled?() == true { break }", "Engine.draftBreak")
    drain = "        for c in inflight { c.waitUntilCompleted() }"
    replace(drain, drain + "\n        if draftCancelled?() == true { throw CancellationError() }", "Engine.draftDrain")
    replace("        case .apple9Compact:\n            switch (N, K, paired) {", M4_FULL_TILES, "Engine.M4Tiles")
    return source


def stage(source):
    """Backward-compatible entry point for Engine.swift only."""
    return stage_engine(source)


def stage_dir(engine_dir):
    for name, fn in (
        ("GPU.swift", stage_gpu),
        ("Model.swift", stage_model),
        ("Tokenizer.swift", stage_tokenizer),
        ("Engine.swift", stage_engine),
    ):
        p = engine_dir / name
        p.write_text(fn(p.read_text()))


if __name__ == "__main__":
    target = Path(sys.argv[1])
    if target.is_dir():
        stage_dir(target)
    else:
        target.write_text(stage_engine(target.read_text()))
