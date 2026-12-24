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
    let draft = bridge_dir.join("Draft.swift");
    let header = bridge_dir.join("hex_cohere_metal.h");

    for path in [
        &build_script,
        &bundle_module_swift,
        &bridge_swift,
        &weight_mapping,
        &draft,
        &header,
        &sources_dir,
    ] {
        println!("cargo:rerun-if-changed={}", path.display());
    }

    let mut swift_sources = vec![bundle_module_swift, bridge_swift, weight_mapping, draft];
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
    stamp_inputs.push(build_script);
    stamp_inputs.extend_from_slice(&metal_sources);
    let expected_stamp = build_stamp(target, &sdk, &stamp_inputs);

    let up_to_date = object.is_file()
        && fs::read_to_string(&stamp_path).is_ok_and(|stamp| stamp == expected_stamp);
    if !up_to_date {
        let _ = fs::remove_file(&stamp_path);
        stage_engine(&mut swift_sources, &out_dir);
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

// Keep upstream sources and kernels intact. The bridge needs two hooks
// upstream greedy does not expose: early weight prefetch and cancellation
// between GPU batches. Only the compiler's copy of Engine.swift changes.
fn stage_engine(sources: &mut [PathBuf], out_dir: &Path) {
    let engine = sources
        .iter_mut()
        .find(|p| p.ends_with("Engine.swift"))
        .expect("cohere-metal Engine.swift missing");
    let mut source = fs::read_to_string(&*engine).expect("read upstream Engine.swift");
    let init = "        model = try Model(device: gpu.device, folder: folder)";
    replace_once(
        &mut source,
        init,
        &format!("{init}\n        prefetchWeights(model.buffer, on: gpu.queue)"),
    );
    apply_draft_overrides(&mut source);
    *engine = out_dir.join("Engine.swift");
    fs::write(engine, source).expect("stage cohere-metal Engine.swift");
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
        "through lastCapture: Int? = nil) {",
        "through lastCapture: Int? = nil, from firstLayer: Int = 0) {",
    );
    let subsample = "encodeSubsampler(pass, T: T, T1: T1, T2: T2, T3: T3)";
    replace_once(
        source,
        subsample,
        &format!("if firstLayer == 0 {{ {subsample} }}"),
    );
    replace_once(
        source,
        "for i in 0..<count {",
        "for i in firstLayer..<count {",
    );
    let decode = "        let d = try decode(T3: T3, cross: enc, mode: mode, language: language, confidence: confidence) { pass in";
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
