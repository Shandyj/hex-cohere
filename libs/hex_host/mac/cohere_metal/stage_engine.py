"""Port of the checked Engine.swift overrides in fork/cohere-dev's build.rs."""
from pathlib import Path
import sys


def stage(source):
    def replace(before, after):
        nonlocal source
        if source.count(before) != 1:
            raise SystemExit(f"Review cohere-metal override: {before}")
        source = source.replace(before, after)

    load = "        model = try Model(device: gpu.device, folder: folder)"
    replace(load, load + "\n        prefetchWeights(model.buffer, on: gpu.queue)")
    profiler = "    public var profiler: Profiler?"
    replace(profiler, profiler + "\n    var draftCancelled: (() -> Bool)?")
    replace("through lastCapture: Int? = nil) {",
            "through lastCapture: Int? = nil, from firstLayer: Int = 0) {")
    sub = "encodeSubsampler(pass, T: T, T1: T1, T2: T2, T3: T3)"
    replace(sub, "if firstLayer == 0 { " + sub + " }")
    replace("for i in 0..<count {", "for i in firstLayer..<count {")
    decode = ("        let d = try decode(T3: T3, cross: enc, mode: mode, "
              "language: language, confidence: confidence) { pass in")
    replace(decode, """        var draftSeconds: Double?
        if let draftCancelled, heads == nil {
            draftSeconds = try encodeDraft(samples: audio.count, T: T, T1: T1, T2: T2, T3: T3, cancelled: draftCancelled)
        }
""" + decode + "\n            if draftSeconds != nil { return }")
    replace("timing.encoder = d.cb.gpuEndTime - d.cb.gpuStartTime  // GPU",
            "timing.encoder = (draftSeconds ?? 0) + (d.cb.gpuEndTime - d.cb.gpuStartTime)  // GPU")
    replace("            if st[1] != 0 { break }",
            "            if st[1] != 0 || draftCancelled?() == true { break }")
    drain = "        for c in inflight { c.waitUntilCompleted() }"
    replace(drain, drain + "\n        if draftCancelled?() == true { throw CancellationError() }")
    return source


if __name__ == "__main__":
    path = Path(sys.argv[1])
    path.write_text(stage(path.read_text()))
