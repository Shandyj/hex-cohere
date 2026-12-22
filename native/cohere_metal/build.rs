use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

const MODULE_NAME: &str = "HEXCohereMetalBridge";
const KERNELS_DIR_NAME: &str = "CohereMetalKernels";

pub fn compile() {
    let manifest_dir = PathBuf::from(std::env::var_os("CARGO_MANIFEST_DIR").unwrap());
    let out_dir = PathBuf::from(std::env::var_os("OUT_DIR").unwrap());
    let bridge_dir = manifest_dir.join("native/cohere_metal");
    let sources_dir = bridge_dir.join("cohere-metal/Sources/CohereMetal");

    assert!(
        sources_dir.is_dir(),
        "cohere-metal submodule is missing at {}; initialize submodules first",
        sources_dir.display()
    );

    let build_script = bridge_dir.join("build.rs");
    let bundle_module_swift = bridge_dir.join("bundle_module.swift");
    let bridge_swift = bridge_dir.join("bridge.swift");
    let weight_mapping = bridge_dir.join("weight_mapping.swift");
    let detokenizer = bridge_dir.join("Detokenizer.swift");
    let scratch = bridge_dir.join("EncoderScratch.swift");
    let header = bridge_dir.join("hex_cohere_metal.h");

    for path in [
        &build_script,
        &bundle_module_swift,
        &bridge_swift,
        &weight_mapping,
        &detokenizer,
        &scratch,
        &header,
        &sources_dir,
    ] {
        println!("cargo:rerun-if-changed={}", path.display());
    }

    let mut swift_sources = vec![bundle_module_swift, bridge_swift, weight_mapping];
    let mut metal_sources = Vec::new();
    let mut submodule_entries: Vec<PathBuf> = fs::read_dir(&sources_dir)
        .expect("read cohere-metal Sources/CohereMetal")
        .filter_map(|entry| entry.ok().map(|e| e.path()))
        .collect();
    submodule_entries.sort();

    for path in submodule_entries {
        if !path.is_file() {
            continue;
        }
        match path.extension().and_then(|ext| ext.to_str()) {
            Some("swift") => {
                println!("cargo:rerun-if-changed={}", path.display());
                swift_sources.push(path);
            }
            Some("metal") => {
                println!("cargo:rerun-if-changed={}", path.display());
                metal_sources.push(path);
            }
            _ => {}
        }
    }

    assert!(
        metal_sources
            .iter()
            .any(|path| path.file_name().is_some_and(|name| name == "Kernels.metal")),
        "Kernels.metal not found in {}",
        sources_dir.display()
    );

    let sdk_output = Command::new("xcrun")
        .args(["--sdk", "macosx", "--show-sdk-path"])
        .output()
        .expect("xcrun is required to compile the cohere-metal Swift bridge");
    assert!(
        sdk_output.status.success(),
        "could not locate the macOS SDK"
    );
    let sdk = String::from_utf8_lossy(&sdk_output.stdout)
        .trim()
        .to_owned();

    let target = match std::env::var("TARGET").as_deref() {
        Ok("aarch64-apple-darwin") => "arm64-apple-macosx15.0",
        Ok("x86_64-apple-darwin") => "x86_64-apple-macosx15.0",
        Ok(target) => panic!("unsupported macOS target for {MODULE_NAME}: {target}"),
        Err(error) => panic!("TARGET is unavailable: {error}"),
    };

    let object = out_dir.join("cohere_metal.o");
    let stamp_path = out_dir.join("cohere_metal.stamp");
    let mut stamp_inputs = swift_sources.clone();
    stamp_inputs.push(detokenizer.clone());
    stamp_inputs.push(build_script);
    stamp_inputs.push(scratch);
    stamp_inputs.extend_from_slice(&metal_sources);
    let expected_stamp = build_stamp(target, &sdk, &stamp_inputs);

    // Stage even on an object cache hit. sync_kernels must never see the
    // upstream ABI, including when another profile populated the directory.
    stage_striped_kernels(&mut metal_sources, &out_dir);

    let up_to_date = object.is_file()
        && fs::read_to_string(&stamp_path).is_ok_and(|stamp| stamp == expected_stamp);
    if !up_to_date {
        let _ = fs::remove_file(&stamp_path);
        apply_startup_overrides(&mut swift_sources, &out_dir, detokenizer);
        apply_encoder_overrides(&mut swift_sources, &out_dir);
        let status = Command::new("xcrun")
            .args([
                "swiftc",
                "-O",
                "-wmo",
                "-swift-version",
                "5",
                "-parse-as-library",
                "-emit-object",
                "-module-name",
                MODULE_NAME,
                "-sdk",
                &sdk,
                "-target",
                target,
            ])
            .args(&swift_sources)
            .arg("-o")
            .arg(&object)
            .status()
            .expect("xcrun swiftc is required to compile the cohere-metal Swift bridge");
        assert!(status.success(), "{MODULE_NAME} compilation failed");
        fs::write(&stamp_path, expected_stamp).expect("write cohere_metal build stamp");
    }

    sync_kernels(&out_dir, &metal_sources);

    println!("cargo:rustc-link-arg={}", object.display());
    for framework in [
        "Accelerate",
        "AVFoundation",
        "CoreML",
        "Foundation",
        "IOKit",
        "Metal",
    ] {
        println!("cargo:rustc-link-lib=framework={framework}");
    }
}

// CI checks out the Stable pin or Dev's upstream main. Only change the
// compiler inputs, never that checkout. Hash the originals in build_stamp
// above so an upstream change always rechecks these assumptions.
fn apply_startup_overrides(sources: &mut [PathBuf], out_dir: &Path, detokenizer: PathBuf) {
    let tokenizer = sources
        .iter_mut()
        .find(|path| path.ends_with("Tokenizer.swift"))
        .expect("cohere-metal Tokenizer.swift missing; review Detokenizer.swift");
    // The entire upstream type is replaced. Catch semantic changes even
    // when its Swift interface stays the same (last reviewed at e7611bee).
    let digest = Command::new("/usr/bin/shasum")
        .args(["-a", "256"])
        .arg(&*tokenizer)
        .output()
        .expect("hash cohere-metal Tokenizer.swift");
    assert!(
        digest.status.success()
            && digest
                .stdout
                .starts_with(b"9bc697c13d2e7f431d4d55fe4e602085c124613188e45460da49475961095039 "),
        "cohere-metal Tokenizer.swift changed; check decoding parity before updating the override"
    );
    *tokenizer = detokenizer;

    let engine = sources
        .iter_mut()
        .find(|path| path.ends_with("Engine.swift"))
        .expect("cohere-metal Engine.swift missing; review weight prefetch");
    let source = fs::read_to_string(&*engine).expect("read cohere-metal Engine.swift");
    let init = "        model = try Model(device: gpu.device, folder: folder)\n";
    assert!(
        source.matches(init).count() == 1
            && source.contains(r#"try transcribeChunk(Engine.oneSecondOfSilence[...], mode: .clean, language: "en")"#),
        "cohere-metal Engine initialization or keepWarm changed; review startup overrides"
    );
    let patched = source.replace(
        init,
        &format!("{init}        prefetchWeights(model.buffer, on: gpu.queue)\n"),
    );
    *engine = out_dir.join("Engine.swift");
    fs::write(engine, patched).expect("write cohere-metal Engine.swift with weight prefetch");
}

// Fail closed on upstream changes. Never write back through a submodule path.
fn replace_once(source: &mut String, from: &str, to: &str) {
    assert_eq!(
        source.matches(from).count(),
        1,
        "review cohere-metal override: {from}"
    );
    *source = source.replacen(from, to, 1);
}

fn replace_block(source: &mut String, start: &str, end: &str, replacement: &str) {
    let (before, rest) = source
        .split_once(start)
        .expect("missing cohere-metal block");
    let (_, after) = rest
        .split_once(end)
        .expect("missing cohere-metal block end");
    assert!(
        !rest.contains(start),
        "ambiguous cohere-metal block: {start}"
    );
    *source = format!("{before}{replacement}{end}{after}");
}

fn apply_encoder_overrides(sources: &mut [PathBuf], out_dir: &Path) {
    // The startup override already staged this file and inserted weight prefetch.
    let engine = out_dir.join("Engine.swift");
    let mut source = fs::read_to_string(&engine).expect("read staged Engine.swift");
    replace_block(
        &mut source,
        "        sub0 = bp(max(maxT1",
        "        let cknW = b(",
        r#"        // Tracked, in-order dispatches. A holds the stripe, pw1, Split-K
        // partials and merged KV in succession. B and C alternate across
        // layers. B stays live as transposed KV for the entire decode.
        let stripe = min(maxT1, 2 * Self.stripeRows + 1) * 64 * Self.channelBytes
        let stage1 = maxT2 * 32 * Self.channelBytes
        let stage2 = maxT3 * 16 * Self.channelBytes
        let kv = L * maxT3 * 2 * DD * 2
        let partials = Self.partialBytes(rows: maxT3, dim: D, ffn: F)
        let a = bp(max(stripe, stage1, partials, kv))
        let bWork = bp(max(stage1, stage2, maxT3 * max(F, 3 * D) * 2, kv))
        let c = bp(max(stage2, maxT3 * D * 2))
        sub0 = a
        sub1p = a
        sub1 = bWork
        sub2 = bWork
        h = bWork
        qkv = bWork
        g = bWork
        crossKV = bWork
        sub2p = c
        xn = c
        ah = c
        g2 = c
        enc = c
        x = bp(maxT3 * D * 4)  // independent FP32 residual, including head captures
"#,
    );
    replace_block(
        &mut source,
        "        // subsampler\n        var e = pass.begin(\"sub_conv0\")",
        "        var tBytes = Int32(T3)",
        r#"        let range = layers ?? encRefs.layers.indices
        if range.lowerBound == 0 { encodeSubsampler(pass, T: T, T1: T1, T2: T2, T3: T3) }
        var e: MTLComputeCommandEncoder
"#,
    );
    apply_draft_overrides(&mut source);
    // An old library must fail pipeline lookup instead of interpreting
    // the new int4 stripe parameters as the old int2 / int3 ABI.
    for name in ["sub_conv0", "sub_dw"] {
        let old = format!("\"{name}\"");
        assert_eq!(
            source.matches(&old).count(),
            2,
            "review {name} pipeline bindings"
        );
        source = source.replace(&old, &format!("\"{name}_striped\""));
    }
    // Reject a future Split-K choice that would bind A as both the
    // partials and a projection's input/output. Check once at model load.
    let split = "if let sk = Engine.gemmSplitK(profile: gpu.profile, isQ8: isQ8, M: M, N: N, K: K, epi: epi) {";
    replace_once(
        &mut source,
        split,
        &format!(
            r#"{split}
                    guard epi != .silu && wt != "dec.0.cross.kv.w" else {{
                        throw EngineError.badModel("Split-K conflicts with encoder scratch")
                    }}"#
        ),
    );
    source.push_str(include_str!("EncoderScratch.swift"));
    fs::write(engine, source).expect("write striped Engine.swift");

    let calibration = sources
        .iter_mut()
        .find(|p| p.ends_with("Engine+Calibrate.swift"))
        .expect("missing calibration");
    let mut source = fs::read_to_string(&*calibration).expect("read calibration");
    replace_block(
        &mut source,
        "    private func encodeSubsamplerOnly(",
        "    private func encodeSingleEncLayer(",
        "",
    );
    replace_once(
        &mut source,
        "encodeSubsamplerOnly(passPre,",
        "encodeSubsampler(passPre,",
    );
    *calibration = out_dir.join("Engine+Calibrate.swift");
    fs::write(calibration, source).expect("write striped calibration");
}

// A queued Finish must not wait for a discarded full-model draft to run all
// 48 layers and generate the entire transcript. Reuse the upstream layer body
// and its original full-range path for every non-speculative call.
fn apply_draft_overrides(source: &mut String) {
    replace_once(
        source,
        "    public var profiler: Profiler?",
        "    public var profiler: Profiler?\n    var draftCancelled: (() -> Bool)?",
    );
    replace_once(
        source,
        "T2: Int, T3: Int, heads: AlignmentHeads? = nil) {",
        "T2: Int, T3: Int, heads: AlignmentHeads? = nil, layers: Range<Int>? = nil) {",
    );
    replace_once(
        source,
        "        for (i, l) in encRefs.layers.enumerated() {",
        "        for i in range {\n            let l = encRefs.layers[i]",
    );
    let norm = "        rmsnorm(pass, x: x, wOff: encRefs.encOutNorm,";
    replace_once(
        source,
        norm,
        &format!(
            "        guard range.upperBound == encRefs.layers.endIndex else {{ return }}\n{norm}"
        ),
    );
    let decode =
        "        let d = try decode(T3: T3, cross: enc, mode: mode, language: language) { pass in";
    replace_once(
        source,
        decode,
        &format!(
            r#"        var draftSeconds: Double?
        if let draftCancelled, heads == nil {{
            draftSeconds = try encodeDraft(samples: audio.count, T: T, T1: T1, T2: T2, T3: T3, cancelled: draftCancelled)
        }}
{decode}
            if draftSeconds != nil {{ return }}"#
        ),
    );
    replace_once(
        source,
        "timing.encoder = d.cb.gpuEndTime - d.cb.gpuStartTime  // GPU",
        "timing.encoder = (draftSeconds ?? 0) + (d.cb.gpuEndTime - d.cb.gpuStartTime)  // GPU",
    );
    replace_once(
        source,
        "            if st[1] != 0 { break }",
        "            if st[1] != 0 || draftCancelled?() == true { break }",
    );
    let drain = "        for c in inflight { c.waitUntilCompleted() }";
    replace_once(
        source,
        drain,
        &format!("{drain}\n        if draftCancelled?() == true {{ throw CancellationError() }}"),
    );
}

fn stage_striped_kernels(sources: &mut [PathBuf], out_dir: &Path) {
    let kernel = sources
        .iter_mut()
        .find(|p| p.ends_with("Kernels.metal"))
        .expect("missing Kernels.metal");
    let mut source = fs::read_to_string(&*kernel).expect("read Kernels.metal");
    for (old, new) in [
        ("kernel void sub_conv0(", "kernel void sub_conv0_striped("),
        (
            "int2 &dims [[buffer(4)]],  // (T, T1)",
            "int4 &dims [[buffer(4)]],  // (T, stripe rows, first conv row, unused)",
        ),
        (
            "2 * t + dt - 1, fi = 2 * f0",
            "2 * (t + dims.z) + dt - 1, fi = 2 * f0",
        ),
        ("kernel void sub_dw(", "kernel void sub_dw_striped("),
        ("dims = (Ti, To, Fi).", "dims = (Ti, To, Fi, leading halo)."),
        ("int3 &dims [[buffer(4)]],", "int4 &dims [[buffer(4)]],"),
        (
            "const int ti = 2 * t + dt - 1;",
            "const int ti = 2 * t + dims.w + dt - 1;",
        ),
    ] {
        replace_once(&mut source, old, new);
    }
    *kernel = out_dir.join("Kernels.metal");
    fs::write(kernel, source).expect("stage striped Kernels.metal");
}

/// Target, SDK, and a hash of every input's path and contents, so any edit
/// (or a checkout that moves mtimes backwards) recompiles the object.
fn build_stamp(target: &str, sdk: &str, inputs: &[PathBuf]) -> String {
    use std::hash::{Hash, Hasher};
    let mut hasher = std::collections::hash_map::DefaultHasher::new();
    for path in inputs {
        path.hash(&mut hasher);
        fs::read(path)
            .expect("read cohere-metal bridge input")
            .hash(&mut hasher);
    }
    format!("{target}\n{sdk}\n{:016x}\n", hasher.finish())
}

fn sync_kernels(out_dir: &Path, metal_sources: &[PathBuf]) {
    // The profile directory is the parent of Cargo's `build` directory in every
    // OUT_DIR layout, including 1.100's `build/<pkg>/<hash>/out`.
    let profile_dir = out_dir
        .ancestors()
        .find(|path| path.ends_with("build"))
        .and_then(|path| path.parent())
        .expect("OUT_DIR is not inside a Cargo build directory");
    let kernels_dir = profile_dir.join(KERNELS_DIR_NAME);
    fs::create_dir_all(&kernels_dir).expect("create CohereMetalKernels directory");

    let pid = std::process::id();
    for source in metal_sources {
        let name = source.file_name().expect("metal source file name");
        let dest = kernels_dir.join(name);
        let bytes = fs::read(source).expect("read Metal kernel source");
        if fs::read(&dest).is_ok_and(|existing| existing == bytes) {
            continue;
        }
        let temp = kernels_dir.join(format!(".{}.{pid}.tmp", name.to_string_lossy()));
        fs::write(&temp, &bytes).expect("write temporary Metal kernel source");
        fs::rename(&temp, &dest).expect("install Metal kernel source");
    }
    // Drop kernels the pinned submodule no longer ships (never another
    // build's temporary file).
    for entry in fs::read_dir(&kernels_dir).expect("read CohereMetalKernels directory") {
        let path = entry.expect("CohereMetalKernels entry").path();
        let stale = path.extension().is_some_and(|ext| ext == "metal")
            && !metal_sources
                .iter()
                .any(|source| source.file_name() == path.file_name());
        if stale {
            let _ = fs::remove_file(&path);
        }
    }
}
