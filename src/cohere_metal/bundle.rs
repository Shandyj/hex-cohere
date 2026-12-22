//! Pinned Cohere Transcribe 2 model bundles for the macOS Metal runtime.
//! Both sizes use an 8-bit encoder. The full model also keeps its output
//! projection at 8 bits.

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU8, AtomicU64, Ordering};

use color_eyre::Result;
use color_eyre::eyre::{WrapErr, bail, eyre};

use crate::durable::{sync_directory, sync_file};
use crate::transcription::models::{self, ModelPreparationStage, TranscriptionModelId};

const FULL_DOWNLOAD: &str = "https://huggingface.co/jshandy/cohere-transcribe-2.0-metal-q8q4-head-q8/resolve/217405df0ec51b953ad432b275ed40a5d78ddd6e";

struct BundleSpec {
    dir_name: &'static str,
    cache_dir_name: &'static str,
    display_name: &'static str,
    local_env: &'static str,
    url_env: &'static str,
    base_url: Option<&'static str>,
    hosted_index_sha256: Option<&'static str>,
    files: &'static [BundleFile],
}

struct BundleFile {
    name: &'static str,
    bytes: u64,
    sha256: &'static str,
}

const VOCAB: BundleFile = BundleFile {
    name: "vocab.json",
    bytes: 170_589,
    sha256: "71fdbd5e26b07d5310d59ab46e3dda6e2bc9f143e9ed21a4c47b14ab1604517e",
};

// Pin both the export and the four file digests. No Python or model conversion
// is needed on a fresh install.
const NANO_FILES: &[BundleFile] = &[
    BundleFile {
        name: "weights.bin",
        bytes: 484_884_480,
        sha256: "611d35c61de34ddea2b4671a5b60ee4dd01d93dd563df1a953e6f509bd55629e",
    },
    BundleFile {
        name: "index.json",
        bytes: 93_690,
        sha256: "af3daac0b9a218d74a8322bbe0f0896d6de3fcbc5a801ad195973d39fe0bb9e0",
    },
    VOCAB,
    BundleFile {
        name: "alignment.json",
        bytes: 599_106,
        sha256: "8d9588869cf05c4244e33fd797fafb38677d30ff9fc18f27f50a805d228551f3",
    },
];

// Cohere Transcribe 2.0 (2.15B) exported with 8-bit encoder and 8-bit decoder
// (`--encoder-quant q8 --decoder-quant q8`). No alignment.json because
// cohere-metal's word-timestamp heads support Nano only.
const FULL_Q8_FILES: &[BundleFile] = &[
    BundleFile {
        name: "weights.bin",
        bytes: 2_200_403_968,
        sha256: "d41b964af96ea417d3314201cd0508470ccbb2113db6c526f87b5526dabb8ea8",
    },
    BundleFile {
        name: "index.json",
        bytes: 176_783,
        sha256: "d22b388379dc9204260dc42d077bd118c9164e43deffdd8cf1f33b4ce00f21dc",
    },
    VOCAB,
];

// native/cohere_metal/pack_full.py preserves the q8 encoder and output
// head, packing the decoder layers directly from the fp16 export. The
// embedded tensor dtypes select the zero-copy kernels at load time.
const FULL_MIXED_FILES: &[BundleFile] = &[
    BundleFile {
        name: "weights.bin",
        bytes: 2_155_970_560,
        sha256: "aea790894e03a2fa09a1513f42c6d384c640d7466cce9f8c76280531bab0d052",
    },
    BundleFile {
        name: "index.json",
        bytes: 177_506,
        sha256: "82d4147ea0e65c2620bbf2a7127d1142e0ba43c9cd1191fdf5e44b6f5fa70413",
    },
    VOCAB,
];

const NANO_SPEC: BundleSpec = BundleSpec {
    dir_name: "cohere-metal-nano-q8q4",
    cache_dir_name: "nano-q8q4",
    display_name: "Cohere Transcribe 2 Nano (Metal)",
    local_env: "HEX_COHERE_METAL_LOCAL_BUNDLE",
    url_env: "HEX_COHERE_METAL_BUNDLE_URL",
    base_url: Some(
        "https://huggingface.co/Xylene33/cohere-transcribe-2.0-nano-metal-q8q4/resolve/606b4964f50c1a5682b8f0e3280401228a08e19d",
    ),
    // The hosted index records source revision 5c711e6 instead of bb5db01.
    // All other bytes, including the weights, match the original local export.
    hosted_index_sha256: Some("de8e0889760a76b8f28f29ce78341ef1bde7f123b2ca338f1ef4935d7de87bb3"),
    files: NANO_FILES,
};

const FULL_Q8_SPEC: BundleSpec = BundleSpec {
    dir_name: "cohere-metal-full-q8",
    cache_dir_name: "full-q8",
    display_name: "Cohere Transcribe 2 (Metal)",
    local_env: "HEX_COHERE_METAL_FULL_LOCAL_BUNDLE",
    url_env: "HEX_COHERE_METAL_FULL_BUNDLE_URL",
    base_url: None,
    hosted_index_sha256: None,
    files: FULL_Q8_FILES,
};

const FULL_MIXED_SPEC: BundleSpec = BundleSpec {
    dir_name: "cohere-metal-full-q8q4-head-q8",
    cache_dir_name: "full-q8q4-head-q8",
    url_env: "HEX_COHERE_METAL_FULL_MIXED_BUNDLE_URL",
    files: FULL_MIXED_FILES,
    ..FULL_Q8_SPEC
};

// The first spec is preferred for new installations. An existing q8/q8
// installation or local export remains usable without another download.
fn variants(model: TranscriptionModelId) -> &'static [BundleSpec] {
    match model {
        TranscriptionModelId::CohereTranscribe2NanoMetal => &[NANO_SPEC],
        TranscriptionModelId::CohereTranscribe2Metal => &[FULL_MIXED_SPEC, FULL_Q8_SPEC],
        _ => &[],
    }
}

fn require_spec(model: TranscriptionModelId) -> Result<&'static BundleSpec> {
    variants(model)
        .first()
        .ok_or_else(|| eyre!("{} is not a cohere-metal model", model.as_str()))
}

fn installed_spec(model: TranscriptionModelId, root: &Path) -> Option<&'static BundleSpec> {
    variants(model)
        .iter()
        .find(|spec| is_installed_at(spec.files, &root.join(spec.dir_name)))
}

const fn total_bytes(files: &[BundleFile]) -> u64 {
    let mut sum = 0;
    let mut index = 0;
    while index < files.len() {
        sum += files[index].bytes;
        index += 1;
    }
    sum
}

/// Total size in bytes of the pinned bundle files for `model`.
pub fn total_bytes_for(model: TranscriptionModelId) -> Option<u64> {
    variants(model).first().map(|spec| total_bytes(spec.files))
}

/// Where the installed bundle for `model` lives under Hex's models directory.
pub fn folder(model: TranscriptionModelId) -> Result<PathBuf> {
    let root = models::models_dir()?;
    let spec = installed_spec(model, &root).unwrap_or(require_spec(model)?);
    Ok(root.join(spec.dir_name))
}

/// Whether all pinned bundle files for `model` are present at their expected
/// sizes (size-only check, matching Hex's GGUF check).
pub fn is_installed(model: TranscriptionModelId) -> bool {
    models::models_dir().is_ok_and(|dir| installed_spec(model, &dir).is_some())
}

/// Installs the pinned bundle folder for `model` from a local bundle directory
/// or configured remote URL, verifying every file's size and SHA-256 in a
/// sibling `.partial` directory before renaming it atomically into place.
pub fn install(
    model: TranscriptionModelId,
    canceled: &AtomicBool,
    downloaded_bytes: &AtomicU64,
    stage: &AtomicU8,
) -> Result<PathBuf> {
    let root = models::models_dir()?;
    if let Some(spec) = installed_spec(model, &root) {
        models::check_canceled(canceled)?;
        downloaded_bytes.store(total_bytes(spec.files), Ordering::Relaxed);
        return Ok(root.join(spec.dir_name));
    }
    let (spec, source) = install_source(model, resolve_source)?;
    let dest = root.join(spec.dir_name);
    install_into(
        spec.files,
        spec.hosted_index_sha256,
        &source,
        &dest,
        canceled,
        downloaded_bytes,
        stage,
    )
}

/// Moves the installed bundle for `model`, and any `.partial` left by an
/// interrupted install, to the Trash. Refuses while a download holds the
/// models lock.
pub fn remove(model: TranscriptionModelId) -> Result<()> {
    require_spec(model)?;
    let dir = models::models_dir()?;
    for spec in variants(model) {
        remove_at_with(&dir.join(spec.dir_name), crate::meeting::move_to_trash)?;
    }
    Ok(())
}

/// Whether the bundle for `model` or a partial install of it is on disk.
pub fn on_disk(model: TranscriptionModelId) -> bool {
    models::models_dir().is_ok_and(|dir| {
        variants(model).iter().any(|s| {
            let dest = dir.join(s.dir_name);
            dest.exists() || partial_folder(&dest).exists()
        })
    })
}

fn remove_at_with(folder: &Path, mut move_to_trash: impl FnMut(&Path) -> Result<()>) -> Result<()> {
    use fs2::FileExt;
    let Some(directory) = folder.parent().filter(|directory| directory.is_dir()) else {
        return Ok(());
    };
    let lock = fs::File::create(directory.join(".download.lock"))?;
    match lock.try_lock_exclusive() {
        Ok(()) => {}
        Err(error) if crate::durable::lock_contended(&error) => {
            bail!("A model download is in progress. Try again when it finishes.")
        }
        Err(error) => return Err(error.into()),
    }
    for entry in [folder.to_path_buf(), partial_folder(folder)] {
        if entry.exists() {
            move_to_trash(&entry)
                .wrap_err_with(|| format!("could not delete {}", entry.display()))?;
        }
    }
    sync_directory(directory)?;
    Ok(())
}

#[derive(Debug, Eq, PartialEq)]
enum Source {
    Local(PathBuf),
    Remote(String),
}

fn install_source(
    model: TranscriptionModelId,
    resolve: impl Fn(&BundleSpec) -> Result<Source>,
) -> Result<(&'static BundleSpec, Source)> {
    // Each remote URL identifies one export, including the original q8 URL.
    let mut spec = require_spec(model)?;
    let source = resolve(spec).or_else(|error| {
        // Preserve legacy q8 caches and explicitly configured mirrors before
        // falling back to the public mixed-precision pack.
        if model != TranscriptionModelId::CohereTranscribe2Metal {
            return Err(error);
        }
        if let Ok(source) = resolve(&FULL_Q8_SPEC) {
            spec = &FULL_Q8_SPEC;
            return Ok(source);
        }
        Ok(Source::Remote(FULL_DOWNLOAD.into()))
    })?;
    // An explicit local override may point at either export. The size
    // selects the pin table only. install_into still verifies every SHA.
    let spec = match &source {
        Source::Local(dir) => variants(model)
            .iter()
            .find(|s| is_installed_at(s.files, dir))
            .unwrap_or(spec),
        Source::Remote(_) => spec,
    };
    Ok((spec, source))
}

fn resolve_source(spec: &BundleSpec) -> Result<Source> {
    resolve_source_from(
        spec,
        std::env::var_os(spec.local_env).map(PathBuf::from),
        crate::app_paths::home_dir(),
        std::env::var(spec.url_env).ok(),
        spec.base_url,
    )
}

fn resolve_source_from(
    spec: &BundleSpec,
    local_env: Option<PathBuf>,
    home_dir: Option<PathBuf>,
    url_env: Option<String>,
    default_url: Option<&str>,
) -> Result<Source> {
    if let Some(path) = local_env.filter(|path| !path.as_os_str().is_empty()) {
        return Ok(Source::Local(path));
    }
    if let Some(cache) = home_dir
        .map(|home| {
            home.join(".cache")
                .join("cohere-metal")
                .join(spec.cache_dir_name)
        })
        .filter(|path| {
            // A partially copied upgrade must not shadow a working q8 cache.
            // Explicit local overrides above still get a precise install error.
            if spec.cache_dir_name == FULL_MIXED_SPEC.cache_dir_name {
                is_installed_at(spec.files, path)
            } else {
                path.is_dir()
            }
        })
    {
        return Ok(Source::Local(cache));
    }
    if let Some(url) = url_env
        .map(|url| url.trim().to_owned())
        .filter(|url| !url.is_empty())
    {
        return Ok(Source::Remote(url));
    }
    if let Some(url) = default_url.map(str::trim).filter(|url| !url.is_empty()) {
        return Ok(Source::Remote(url.to_owned()));
    }
    bail!(
        "{} is not in the local cache and no download URL is configured.",
        spec.display_name
    );
}

fn is_installed_at(files: &[BundleFile], dest: &Path) -> bool {
    files.iter().all(|file| {
        fs::metadata(dest.join(file.name))
            .is_ok_and(|metadata| metadata.is_file() && metadata.len() == file.bytes)
    })
}

fn partial_folder(dest: &Path) -> PathBuf {
    let mut name = dest.file_name().unwrap_or_default().to_os_string();
    name.push(".partial");
    dest.with_file_name(name)
}

fn file_url(base_url: &str, name: &str) -> String {
    format!("{}/{}", base_url.trim_end_matches('/'), name)
}

fn partial_bytes_on_disk(
    files: &[BundleFile],
    partial: &Path,
    exclude_index: Option<usize>,
) -> u64 {
    files
        .iter()
        .enumerate()
        .filter(|(index, _)| Some(*index) != exclude_index)
        .map(|(_, file)| {
            fs::metadata(partial.join(file.name))
                .map_or(0, |metadata| metadata.len().min(file.bytes))
        })
        .sum()
}

fn install_into(
    files: &[BundleFile],
    hosted_index_sha256: Option<&str>,
    source: &Source,
    dest: &Path,
    canceled: &AtomicBool,
    downloaded_bytes: &AtomicU64,
    stage: &AtomicU8,
) -> Result<PathBuf> {
    install_with_fetcher(
        files,
        hosted_index_sha256,
        dest,
        canceled,
        downloaded_bytes,
        stage,
        |file, partial_file, progress| match source {
            Source::Local(src_dir) => {
                let src = src_dir.join(file.name);
                let copied = fs::copy(&src, partial_file).wrap_err_with(|| {
                    format!("could not copy {} from {}", file.name, src_dir.display())
                })?;
                progress(copied);
                Ok(())
            }
            Source::Remote(base_url) => download_remote_file(
                &file_url(base_url, file.name),
                file,
                partial_file,
                canceled,
                progress,
            ),
        },
    )
}

fn download_remote_file(
    url: &str,
    file: &BundleFile,
    partial_file: &Path,
    canceled: &AtomicBool,
    progress: impl FnMut(u64),
) -> Result<()> {
    let fetched = crate::net::download(
        &crate::net::Download {
            url,
            user_agent: &format!("hex/{}", crate::VERSION),
            size: Some(file.bytes),
            canceled: Some(canceled),
        },
        partial_file,
        progress,
    );
    if let Err(error) = fetched {
        models::check_canceled(canceled)?;
        let host = crate::net::host(url);
        bail!(
            "{error}\n\nCheck your connection, then retry. \
             On a managed network, ask IT to allow downloads from {host}. \
             Download progress is kept for retry."
        );
    }
    Ok(())
}

fn install_with_fetcher<F>(
    files: &[BundleFile],
    hosted_index_sha256: Option<&str>,
    dest: &Path,
    canceled: &AtomicBool,
    downloaded_bytes: &AtomicU64,
    stage: &AtomicU8,
    mut fetch: F,
) -> Result<PathBuf>
where
    F: FnMut(&BundleFile, &Path, &mut dyn FnMut(u64)) -> Result<()>,
{
    ModelPreparationStage::Downloading.store(stage);
    models::check_canceled(canceled)?;
    let parent = dest
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
        .ok_or_else(|| {
            eyre!(
                "bundle destination has no parent directory: {}",
                dest.display()
            )
        })?;
    fs::create_dir_all(parent)?;
    let partial = partial_folder(dest);
    let total = total_bytes(files);

    // Hold Hex's shared downloads lock so two processes cannot race on the
    // same bundle folder, reporting in-progress bytes while waiting.
    let _lock = models::lock_downloads(parent, canceled, || {
        downloaded_bytes.store(
            partial_bytes_on_disk(files, &partial, None).min(total),
            Ordering::Relaxed,
        );
    })?;
    models::check_canceled(canceled)?;

    if is_installed_at(files, dest) {
        downloaded_bytes.store(total, Ordering::Relaxed);
        return Ok(dest.to_path_buf());
    }

    if partial.is_file() {
        fs::remove_file(&partial)?;
    }
    fs::create_dir_all(&partial)?;

    // Discard any oversized partial files left from an incompatible or corrupt
    // transfer while keeping valid prefixes intact so remote downloads resume.
    for file in files {
        let partial_file = partial.join(file.name);
        if fs::metadata(&partial_file).is_ok_and(|metadata| metadata.len() > file.bytes) {
            fs::remove_file(&partial_file)?;
        }
    }
    downloaded_bytes.store(
        partial_bytes_on_disk(files, &partial, None).min(total),
        Ordering::Relaxed,
    );

    ModelPreparationStage::Downloading.store(stage);
    for (index, file) in files.iter().enumerate() {
        models::check_canceled(canceled)?;
        let partial_file = partial.join(file.name);
        let other_bytes = partial_bytes_on_disk(files, &partial, Some(index));
        let mut on_progress = |bytes: u64| {
            downloaded_bytes.store(
                (other_bytes + bytes.min(file.bytes)).min(total),
                Ordering::Relaxed,
            );
        };
        fetch(file, &partial_file, &mut on_progress)?;
        models::check_canceled(canceled)?;
    }

    ModelPreparationStage::Verifying.store(stage);
    for file in files {
        models::check_canceled(canceled)?;
        let partial_file = partial.join(file.name);
        if let Err(error) = verify_file(&partial_file, file, hosted_index_sha256, canceled) {
            if !canceled.load(Ordering::Relaxed) {
                let _ = fs::remove_file(&partial_file);
            }
            return Err(error);
        }
        sync_file(&partial_file)?;
    }
    sync_directory(&partial)?;
    models::check_canceled(canceled)?;

    // Only promote once all four files are verified and synced. If a broken or
    // incomplete folder already sits at `dest`, remove it right before rename.
    if dest.exists() {
        if dest.is_dir() {
            fs::remove_dir_all(dest)?;
        } else {
            fs::remove_file(dest)?;
        }
    }
    fs::rename(&partial, dest)?;
    sync_directory(parent)?;
    downloaded_bytes.store(total, Ordering::Relaxed);
    Ok(dest.to_path_buf())
}

fn verify_file(
    path: &Path,
    file: &BundleFile,
    hosted_index_sha256: Option<&str>,
    canceled: &AtomicBool,
) -> Result<()> {
    let metadata = fs::metadata(path)?;
    if metadata.len() != file.bytes {
        bail!(
            "downloaded {} bytes for {}, expected {}",
            metadata.len(),
            file.name,
            file.bytes
        );
    }
    let actual = models::sha256_hex(path, Some(canceled))?;
    let matches_hosted_index =
        file.name == "index.json" && hosted_index_sha256.is_some_and(|sha| actual == sha);
    if actual != file.sha256 && !matches_hosted_index {
        bail!("checksum mismatch for {}", file.name);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use std::io::Write;
    use std::sync::atomic::AtomicUsize;

    use sha2::{Digest, Sha256};

    use super::*;

    static NEXT_SCRATCH: AtomicUsize = AtomicUsize::new(0);

    struct Scratch(PathBuf);

    impl Scratch {
        fn new(tag: &str) -> Self {
            let id = NEXT_SCRATCH.fetch_add(1, Ordering::Relaxed);
            let dir = std::env::temp_dir().join(format!(
                "hex-cohere-bundle-{tag}-{}-{id}",
                std::process::id()
            ));
            let _ = fs::remove_dir_all(&dir);
            fs::create_dir_all(&dir).unwrap();
            Self(dir)
        }

        fn path(&self) -> &Path {
            &self.0
        }
    }

    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn sha256_str(bytes: &[u8]) -> &'static str {
        let hex: String = Sha256::digest(bytes)
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect();
        Box::leak(hex.into_boxed_str())
    }

    struct FakeBundle {
        files: Vec<BundleFile>,
        payloads: Vec<(&'static str, Vec<u8>)>,
    }

    impl FakeBundle {
        fn new() -> Self {
            let payloads: Vec<(&'static str, Vec<u8>)> = vec![
                ("weights.bin", vec![0xAB; 4096]),
                ("index.json", br#"{"layers":4}"#.to_vec()),
                ("vocab.json", br#"{"tokens":["hello","world"]}"#.to_vec()),
                ("alignment.json", br#"{"offsets":[0,1,2,3]}"#.to_vec()),
            ];
            let files = payloads
                .iter()
                .map(|(name, data)| BundleFile {
                    name,
                    bytes: data.len() as u64,
                    sha256: sha256_str(data),
                })
                .collect();
            Self { files, payloads }
        }

        fn write_source(&self, dir: &Path) {
            fs::create_dir_all(dir).unwrap();
            for (name, data) in &self.payloads {
                fs::write(dir.join(name), data).unwrap();
            }
        }

        fn total_bytes(&self) -> u64 {
            total_bytes(&self.files)
        }
    }

    #[test]
    fn pinned_table_matches_total_bytes_and_valid_hashes() {
        assert_eq!(
            total_bytes_for(TranscriptionModelId::CohereTranscribe2NanoMetal),
            Some(485_747_865)
        );
        assert_eq!(
            total_bytes_for(TranscriptionModelId::CohereTranscribe2Metal),
            Some(2_156_318_655)
        );
        assert_eq!(NANO_FILES.len(), 4);
        assert_eq!(FULL_Q8_FILES.len(), 3);
        assert_eq!(FULL_MIXED_FILES.len(), 3);
        assert_eq!(total_bytes(FULL_Q8_FILES), 2_200_751_340);
        for file in NANO_FILES
            .iter()
            .chain(FULL_Q8_FILES)
            .chain(FULL_MIXED_FILES)
        {
            assert_eq!(file.sha256.len(), 64);
            assert!(
                file.sha256
                    .bytes()
                    .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
            );
            assert!(file.bytes > 0);
        }
    }

    // Discovery checks sizes. Installation verifies the file hashes.
    fn sparse_bundle(spec: &BundleSpec, dir: &Path) {
        fs::create_dir_all(dir).unwrap();
        for file in spec.files {
            fs::File::create(dir.join(file.name))
                .unwrap()
                .set_len(file.bytes)
                .unwrap();
        }
    }

    #[test]
    fn a_partial_upgrade_does_not_hide_an_installed_full_model() {
        let scratch = Scratch::new("full-variants");
        let dir = scratch.path();
        let full = TranscriptionModelId::CohereTranscribe2Metal;
        let active = || installed_spec(full, dir).map(|s| s.dir_name);
        assert!(active().is_none());

        for spec in [&FULL_Q8_SPEC, &FULL_MIXED_SPEC] {
            let bundle = dir.join(spec.dir_name);
            sparse_bundle(spec, &bundle);
            assert_eq!(active(), Some(spec.dir_name));
            let (pins, _) = install_source(full, |_| Ok(Source::Local(bundle.clone()))).unwrap();
            assert_eq!(pins.dir_name, spec.dir_name);
        }
        fs::remove_file(dir.join(FULL_MIXED_SPEC.dir_name).join("index.json")).unwrap();
        assert_eq!(active(), Some(FULL_Q8_SPEC.dir_name));
        assert!(installed_spec(TranscriptionModelId::CohereTranscribe2NanoMetal, dir).is_none());
    }

    #[test]
    fn fresh_full_download_uses_the_pinned_mixed_model() {
        let (pins, source) = install_source(TranscriptionModelId::CohereTranscribe2Metal, |spec| {
            resolve_source_from(spec, None, None, None, None)
        })
        .unwrap();
        assert_eq!(pins.dir_name, FULL_MIXED_SPEC.dir_name);
        assert_eq!(source, Source::Remote(FULL_DOWNLOAD.into()));
        let revision = FULL_DOWNLOAD.split_once("/resolve/").unwrap().1;
        assert_eq!(revision.len(), 40);
        assert!(revision.bytes().all(|byte| byte.is_ascii_hexdigit()));
    }

    #[test]
    fn a_full_download_uses_the_pins_for_its_configured_url() {
        for spec in [&FULL_Q8_SPEC, &FULL_MIXED_SPEC] {
            let (pins, source) =
                install_source(TranscriptionModelId::CohereTranscribe2Metal, |s| {
                    let url =
                        (s.url_env == spec.url_env).then(|| "https://example.invalid/model".into());
                    resolve_source_from(s, None, None, url, None)
                })
                .unwrap();
            assert_eq!(pins.dir_name, spec.dir_name);
            assert_eq!(
                source,
                Source::Remote("https://example.invalid/model".into())
            );
        }
    }

    #[test]
    fn new_full_installs_prefer_the_mixed_export_once_complete() {
        let scratch = Scratch::new("mixed-source");
        let cache = scratch.path().join(".cache/cohere-metal");
        let mixed = cache.join(FULL_MIXED_SPEC.cache_dir_name);
        fs::create_dir_all(&mixed).unwrap();
        for spec in [&FULL_Q8_SPEC, &FULL_MIXED_SPEC] {
            let dir = cache.join(spec.cache_dir_name);
            sparse_bundle(spec, &dir);
            let (pins, source) =
                install_source(TranscriptionModelId::CohereTranscribe2Metal, |s| {
                    resolve_source_from(s, None, Some(scratch.path().to_owned()), None, None)
                })
                .unwrap();
            assert_eq!(pins.cache_dir_name, spec.cache_dir_name);
            assert_eq!(source, Source::Local(dir));
        }
    }

    #[test]
    fn local_install_succeeds_and_final_folder_appears_only_at_the_end() {
        let scratch = Scratch::new("local-ok");
        let bundle = FakeBundle::new();
        let src = scratch.path().join("source");
        let dest = scratch.path().join("models").join(NANO_SPEC.dir_name);
        bundle.write_source(&src);

        // Verify the final folder never appears while files are being copied.
        let canceled = AtomicBool::new(false);
        let downloaded = AtomicU64::new(0);
        let stage = AtomicU8::new(ModelPreparationStage::Downloading as u8);
        let mut saw_dest_before_finish = false;
        let mut files_copied = 0usize;

        let installed = install_with_fetcher(
            &bundle.files,
            None,
            &dest,
            &canceled,
            &downloaded,
            &stage,
            |file, partial_file, progress| {
                if dest.exists() {
                    saw_dest_before_finish = true;
                }
                assert_eq!(
                    ModelPreparationStage::load(&stage),
                    ModelPreparationStage::Downloading
                );
                let copied = fs::copy(src.join(file.name), partial_file)?;
                progress(copied);
                files_copied += 1;
                if dest.exists() {
                    saw_dest_before_finish = true;
                }
                Ok(())
            },
        )
        .unwrap();

        assert_eq!(installed, dest);
        assert_eq!(files_copied, 4);
        assert!(!saw_dest_before_finish);
        assert!(dest.is_dir());
        assert!(!partial_folder(&dest).exists());
        assert!(is_installed_at(&bundle.files, &dest));
        assert_eq!(downloaded.load(Ordering::Relaxed), bundle.total_bytes());
        assert_eq!(
            ModelPreparationStage::load(&stage),
            ModelPreparationStage::Verifying
        );
        for (name, data) in &bundle.payloads {
            assert_eq!(fs::read(dest.join(name)).unwrap(), *data);
        }

        // Also exercise `install_into` directly with `Source::Local`.
        let dest2 = scratch.path().join("models2").join(NANO_SPEC.dir_name);
        let downloaded2 = AtomicU64::new(0);
        let stage2 = AtomicU8::new(ModelPreparationStage::Downloading as u8);
        let installed2 = install_into(
            &bundle.files,
            None,
            &Source::Local(src),
            &dest2,
            &canceled,
            &downloaded2,
            &stage2,
        )
        .unwrap();
        assert_eq!(installed2, dest2);
        assert!(is_installed_at(&bundle.files, &dest2));
        assert!(!partial_folder(&dest2).exists());
        assert_eq!(downloaded2.load(Ordering::Relaxed), bundle.total_bytes());
    }

    #[test]
    fn checksum_mismatch_errors_without_final_folder_and_deletes_bad_file() {
        let scratch = Scratch::new("bad-sha");
        let bundle = FakeBundle::new();
        let src = scratch.path().join("source");
        let dest = scratch.path().join("models").join(NANO_SPEC.dir_name);
        bundle.write_source(&src);

        // Corrupt `vocab.json` while keeping the exact pinned byte length.
        let bad_vocab = vec![b'X'; bundle.payloads[2].1.len()];
        fs::write(src.join("vocab.json"), &bad_vocab).unwrap();

        let canceled = AtomicBool::new(false);
        let downloaded = AtomicU64::new(0);
        let stage = AtomicU8::new(ModelPreparationStage::Downloading as u8);
        let err = install_into(
            &bundle.files,
            None,
            &Source::Local(src),
            &dest,
            &canceled,
            &downloaded,
            &stage,
        )
        .unwrap_err();

        assert!(
            err.to_string().contains("checksum mismatch"),
            "unexpected error: {err}"
        );
        assert!(!dest.exists(), "final folder must not exist after mismatch");
        let partial = partial_folder(&dest);
        assert!(
            !partial.join("vocab.json").exists(),
            "bad file must be deleted from .partial"
        );
        // Valid sibling files remain intact so a retry only replaces the bad one.
        assert!(partial.join("weights.bin").is_file());
        assert!(partial.join("index.json").is_file());
    }

    #[test]
    fn already_installed_returns_immediately_without_copying() {
        let scratch = Scratch::new("already-installed");
        let bundle = FakeBundle::new();
        let dest = scratch.path().join("models").join(NANO_SPEC.dir_name);
        bundle.write_source(&dest);

        // Point Source::Local at a missing folder: if install attempted to copy,
        // it would fail with NotFound.
        let missing_src = scratch.path().join("does-not-exist");
        let canceled = AtomicBool::new(false);
        let downloaded = AtomicU64::new(0);
        let stage = AtomicU8::new(ModelPreparationStage::Downloading as u8);

        let installed = install_into(
            &bundle.files,
            None,
            &Source::Local(missing_src),
            &dest,
            &canceled,
            &downloaded,
            &stage,
        )
        .unwrap();
        assert_eq!(installed, dest);
        assert_eq!(downloaded.load(Ordering::Relaxed), bundle.total_bytes());

        // Also assert zero fetcher invocations via `install_with_fetcher`.
        let calls = AtomicUsize::new(0);
        let installed = install_with_fetcher(
            &bundle.files,
            None,
            &dest,
            &canceled,
            &downloaded,
            &stage,
            |_file, _partial_file, _progress| {
                calls.fetch_add(1, Ordering::Relaxed);
                bail!("should not be called when already installed");
            },
        )
        .unwrap();
        assert_eq!(installed, dest);
        assert_eq!(calls.load(Ordering::Relaxed), 0);
    }

    #[test]
    fn canceled_mid_way_stops_install_without_leaving_final_folder() {
        let scratch = Scratch::new("cancel-midway");
        let bundle = FakeBundle::new();
        let src = scratch.path().join("source");
        let dest = scratch.path().join("models").join(NANO_SPEC.dir_name);
        bundle.write_source(&src);

        let canceled = AtomicBool::new(false);
        let downloaded = AtomicU64::new(0);
        let stage = AtomicU8::new(ModelPreparationStage::Downloading as u8);
        let mut fetched = Vec::new();

        let err = install_with_fetcher(
            &bundle.files,
            None,
            &dest,
            &canceled,
            &downloaded,
            &stage,
            |file, partial_file, progress| {
                fetched.push(file.name);
                let copied = fs::copy(src.join(file.name), partial_file)?;
                progress(copied);
                if fetched.len() == 2 {
                    canceled.store(true, Ordering::Relaxed);
                }
                Ok(())
            },
        )
        .unwrap_err();

        assert!(
            err.to_string().contains("canceled"),
            "unexpected error: {err}"
        );
        assert_eq!(fetched, vec!["weights.bin", "index.json"]);
        assert!(
            !dest.exists(),
            "canceled install must not create final folder"
        );
        // Partial files written before cancel stay on disk for resume.
        let partial = partial_folder(&dest);
        assert!(partial.join("weights.bin").is_file());
        assert!(partial.join("index.json").is_file());
        assert!(!partial.join("vocab.json").exists());
    }

    #[test]
    fn partial_files_are_preserved_for_resume_and_oversized_partials_are_reset() {
        let scratch = Scratch::new("resume");
        let bundle = FakeBundle::new();
        let dest = scratch.path().join("models").join(NANO_SPEC.dir_name);
        let partial = partial_folder(&dest);
        fs::create_dir_all(&partial).unwrap();

        // Pre-populate:
        // - `weights.bin`: valid first half (should resume from 2048 bytes).
        // - `index.json`: already complete (should stay intact).
        // - `vocab.json`: oversized corrupt file (should be removed before fetch).
        let weights_prefix = &bundle.payloads[0].1[..2048];
        fs::write(partial.join("weights.bin"), weights_prefix).unwrap();
        fs::write(partial.join("index.json"), &bundle.payloads[1].1).unwrap();
        fs::write(partial.join("vocab.json"), vec![0xFF; 512]).unwrap();

        let canceled = AtomicBool::new(false);
        let downloaded = AtomicU64::new(0);
        let stage = AtomicU8::new(ModelPreparationStage::Downloading as u8);
        let mut observed_existing_lengths = Vec::new();

        let installed = install_with_fetcher(
            &bundle.files,
            None,
            &dest,
            &canceled,
            &downloaded,
            &stage,
            |file, partial_file, progress| {
                let existing = fs::metadata(partial_file).map_or(0, |meta| meta.len());
                observed_existing_lengths.push((file.name, existing));
                let payload = &bundle
                    .payloads
                    .iter()
                    .find(|(name, _)| *name == file.name)
                    .unwrap()
                    .1;
                if existing < file.bytes {
                    let mut out = fs::OpenOptions::new()
                        .create(true)
                        .append(true)
                        .open(partial_file)?;
                    out.write_all(&payload[existing as usize..])?;
                }
                progress(file.bytes);
                Ok(())
            },
        )
        .unwrap();

        assert_eq!(installed, dest);
        assert_eq!(
            observed_existing_lengths,
            vec![
                ("weights.bin", 2048),
                ("index.json", bundle.files[1].bytes),
                ("vocab.json", 0),
                ("alignment.json", 0),
            ]
        );
        assert!(is_installed_at(&bundle.files, &dest));
        assert!(!partial.exists());
        assert_eq!(downloaded.load(Ordering::Relaxed), bundle.total_bytes());
    }

    #[test]
    fn fresh_install_uses_a_pinned_nano_export() {
        let source = resolve_source_from(&NANO_SPEC, None, None, None, NANO_SPEC.base_url).unwrap();
        let Source::Remote(url) = source else {
            panic!("expected a remote export");
        };
        assert!(url.starts_with("https://huggingface.co/"));
        let revision = url.split_once("/resolve/").unwrap().1;
        assert_eq!(revision.len(), 40);
        assert!(revision.bytes().all(|b| b.is_ascii_hexdigit()));
    }

    #[test]
    #[ignore = "downloads the pinned 2.16 GB Metal pack and verifies every file"]
    fn hosted_full_download() {
        let scratch = Scratch::new("hosted-full");
        let dest = scratch.path().join("full");
        let bytes = AtomicU64::new(0);
        install_into(
            FULL_MIXED_FILES,
            None,
            &Source::Remote(FULL_DOWNLOAD.into()),
            &dest,
            &AtomicBool::new(false),
            &bytes,
            &AtomicU8::new(ModelPreparationStage::Downloading as u8),
        )
        .unwrap();
        assert!(is_installed_at(FULL_MIXED_FILES, &dest));
        assert_eq!(bytes.load(Ordering::Relaxed), total_bytes(FULL_MIXED_FILES));
        assert_eq!(fs::read_dir(dest).unwrap().count(), FULL_MIXED_FILES.len());
    }

    #[test]
    #[ignore = "downloads and checks the full Nano export in a temporary directory"]
    fn hosted_nano_download() {
        let scratch = Scratch::new("hosted");
        let source = resolve_source_from(&NANO_SPEC, None, None, None, NANO_SPEC.base_url).unwrap();
        let dest = scratch.path().join("nano");
        let bytes = AtomicU64::new(0);
        install_into(
            NANO_SPEC.files,
            NANO_SPEC.hosted_index_sha256,
            &source,
            &dest,
            &AtomicBool::new(false),
            &bytes,
            &AtomicU8::new(ModelPreparationStage::Downloading as u8),
        )
        .unwrap();
        assert!(is_installed_at(NANO_SPEC.files, &dest));
        assert_eq!(bytes.load(Ordering::Relaxed), total_bytes(NANO_SPEC.files));
    }

    #[test]
    fn source_resolution_follows_precedence_and_errors_clearly_when_unconfigured() {
        let scratch = Scratch::new("source");
        let home = scratch.path().join("home");
        let cache = home.join(".cache").join("cohere-metal").join("nano-q8q4");
        let full_cache = home.join(".cache").join("cohere-metal").join("full-q8");
        let explicit = scratch.path().join("explicit");

        // Nothing configured and no cache directory -> clear single-sentence error.
        let err =
            resolve_source_from(&NANO_SPEC, None, Some(home.clone()), None, None).unwrap_err();
        assert!(!err.to_string().contains('\n'));
        assert!(err.to_string().contains("no download URL"));

        // Default URL used when no env or local cache exists.
        assert_eq!(
            resolve_source_from(
                &NANO_SPEC,
                None,
                Some(home.clone()),
                None,
                Some("https://example.invalid/default")
            )
            .unwrap(),
            Source::Remote("https://example.invalid/default".into())
        );

        // Env URL beats default URL.
        assert_eq!(
            resolve_source_from(
                &NANO_SPEC,
                None,
                Some(home.clone()),
                Some("https://example.invalid/env/".into()),
                Some("https://example.invalid/default")
            )
            .unwrap(),
            Source::Remote("https://example.invalid/env/".into())
        );
        assert_eq!(
            file_url("https://example.invalid/env/", "weights.bin"),
            "https://example.invalid/env/weights.bin"
        );

        // Existing ~/.cache/cohere-metal/nano-q8q4 beats remote URLs.
        fs::create_dir_all(&cache).unwrap();
        assert_eq!(
            resolve_source_from(
                &NANO_SPEC,
                None,
                Some(home.clone()),
                Some("https://example.invalid/env".into()),
                Some("https://example.invalid/default")
            )
            .unwrap(),
            Source::Local(cache)
        );

        // Existing ~/.cache/cohere-metal/full-q8 resolves for the 2.15B 8-bit bundle.
        fs::create_dir_all(&full_cache).unwrap();
        assert_eq!(
            resolve_source_from(&FULL_Q8_SPEC, None, Some(home.clone()), None, None).unwrap(),
            Source::Local(full_cache)
        );

        // Explicit HEX_COHERE_METAL_LOCAL_BUNDLE beats the default cache.
        assert_eq!(
            resolve_source_from(
                &NANO_SPEC,
                Some(explicit.clone()),
                Some(home),
                Some("https://example.invalid/env".into()),
                Some("https://example.invalid/default")
            )
            .unwrap(),
            Source::Local(explicit)
        );
    }

    #[test]
    fn cohere_metal_bundle_removal_trashes_folder_and_respects_download_lock() {
        let directory = std::env::temp_dir().join(format!(
            "hex-cohere-remove-{}-{}",
            std::process::id(),
            NEXT_SCRATCH.fetch_add(1, Ordering::Relaxed),
        ));
        fs::create_dir_all(&directory).unwrap();
        let bundle = directory.join("cohere-metal-nano-q8q4");
        let partial = directory.join("cohere-metal-nano-q8q4.partial");
        fs::create_dir_all(&bundle).unwrap();
        fs::write(bundle.join("weights.bin"), b"weights").unwrap();
        fs::create_dir_all(&partial).unwrap();
        fs::write(partial.join("index.json"), b"{}").unwrap();

        // While a download holds `.download.lock`, removal refuses cleanly.
        let lock = fs::File::create(directory.join(".download.lock")).unwrap();
        fs2::FileExt::lock_exclusive(&lock).unwrap();
        let err = remove_at_with(&bundle, |_| Ok(())).unwrap_err();
        assert!(
            err.to_string().contains("download is in progress"),
            "unexpected error: {err}"
        );
        assert!(bundle.exists());
        drop(lock);

        // Once unlocked, both the bundle folder and any partial folder go to Trash.
        let mut trashed = Vec::new();
        remove_at_with(&bundle, |path| {
            trashed.push(path.to_path_buf());
            fs::remove_dir_all(path)?;
            Ok(())
        })
        .unwrap();
        assert_eq!(trashed, vec![bundle.clone(), partial.clone()]);
        assert!(!bundle.exists());
        assert!(!partial.exists());
        fs::remove_dir_all(directory).unwrap();
    }
}
