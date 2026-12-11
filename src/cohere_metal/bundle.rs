//! Pinned Cohere Transcribe 2 Nano (8-bit) model bundle installation for the
//! macOS `cohere-metal` runtime.

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU8, AtomicU64, Ordering};

use color_eyre::Result;
use color_eyre::eyre::{WrapErr, bail, eyre};

use crate::durable::{sync_directory, sync_file};
use crate::transcription::models::{self, ModelPreparationStage};

const BUNDLE_DIR_NAME: &str = "cohere-metal-nano-q8q4";
const LOCAL_BUNDLE_ENV: &str = "HEX_COHERE_METAL_LOCAL_BUNDLE";
const BUNDLE_URL_ENV: &str = "HEX_COHERE_METAL_BUNDLE_URL";

// Pin both the export and the four file digests. No Python or model conversion
// is needed on a fresh install.
const BUNDLE_BASE_URL: Option<&str> = Some(
    "https://huggingface.co/Xylene33/cohere-transcribe-2.0-nano-metal-q8q4/resolve/606b4964f50c1a5682b8f0e3280401228a08e19d",
);
// The hosted index records source revision 5c711e6 instead of bb5db01.
// All other bytes, including the weights, match the original local export.
const HOSTED_INDEX_SHA256: &str =
    "de8e0889760a76b8f28f29ce78341ef1bde7f123b2ca338f1ef4935d7de87bb3";

struct BundleFile {
    name: &'static str,
    bytes: u64,
    sha256: &'static str,
}

const FILES: &[BundleFile] = &[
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
    BundleFile {
        name: "vocab.json",
        bytes: 170_589,
        sha256: "71fdbd5e26b07d5310d59ab46e3dda6e2bc9f143e9ed21a4c47b14ab1604517e",
    },
    BundleFile {
        name: "alignment.json",
        bytes: 599_106,
        sha256: "8d9588869cf05c4244e33fd797fafb38677d30ff9fc18f27f50a805d228551f3",
    },
];

const fn total_bytes(files: &[BundleFile]) -> u64 {
    let mut sum = 0;
    let mut index = 0;
    while index < files.len() {
        sum += files[index].bytes;
        index += 1;
    }
    sum
}

/// Total size in bytes of the four pinned Nano 8-bit bundle files.
pub const TOTAL_BYTES: u64 = total_bytes(FILES);

/// Where the installed Nano 8-bit bundle lives under Hex's models directory.
pub fn folder() -> Result<PathBuf> {
    Ok(models::models_dir()?.join(BUNDLE_DIR_NAME))
}

/// Whether all four pinned bundle files are present at their expected sizes
/// (size-only check, matching Hex's GGUF check).
pub fn is_installed() -> bool {
    folder().is_ok_and(|dest| is_installed_at(FILES, &dest))
}

/// Installs the Nano 8-bit bundle folder from a local bundle directory or
/// configured remote URL, verifying every file's size and SHA-256 in a sibling
/// `.partial` directory before renaming it atomically into place.
pub fn install(
    canceled: &AtomicBool,
    downloaded_bytes: &AtomicU64,
    stage: &AtomicU8,
) -> Result<PathBuf> {
    let dest = folder()?;
    if is_installed_at(FILES, &dest) {
        models::check_canceled(canceled)?;
        downloaded_bytes.store(TOTAL_BYTES, Ordering::Relaxed);
        return Ok(dest);
    }
    let source = resolve_source()?;
    install_into(FILES, &source, &dest, canceled, downloaded_bytes, stage)
}

/// Moves the installed bundle, and any `.partial` left by an interrupted
/// install, to the Trash. Refuses while a download holds the models lock.
pub fn remove() -> Result<()> {
    remove_at_with(&folder()?, crate::meeting::move_to_trash)
}

/// Whether the bundle or a partial install of it is on disk.
pub fn on_disk() -> bool {
    folder().is_ok_and(|dest| dest.exists() || partial_folder(&dest).exists())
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

fn resolve_source() -> Result<Source> {
    resolve_source_from(
        std::env::var_os(LOCAL_BUNDLE_ENV).map(PathBuf::from),
        crate::app_paths::home_dir(),
        std::env::var(BUNDLE_URL_ENV).ok(),
        BUNDLE_BASE_URL,
    )
}

fn resolve_source_from(
    local_env: Option<PathBuf>,
    home_dir: Option<PathBuf>,
    url_env: Option<String>,
    default_url: Option<&str>,
) -> Result<Source> {
    if let Some(path) = local_env.filter(|path| !path.as_os_str().is_empty()) {
        return Ok(Source::Local(path));
    }
    if let Some(cache) = home_dir
        .map(|home| home.join(".cache").join("cohere-metal").join("nano-q8q4"))
        .filter(|path| path.is_dir())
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
        "Cohere Transcribe 2 Nano (Metal) is not in the local cache and no download URL is configured."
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
    source: &Source,
    dest: &Path,
    canceled: &AtomicBool,
    downloaded_bytes: &AtomicU64,
    stage: &AtomicU8,
) -> Result<PathBuf> {
    install_with_fetcher(
        files,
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
        if let Err(error) = verify_file(&partial_file, file, canceled) {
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

fn verify_file(path: &Path, file: &BundleFile, canceled: &AtomicBool) -> Result<()> {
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
    if actual != file.sha256 && !(file.name == "index.json" && actual == HOSTED_INDEX_SHA256) {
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
        assert_eq!(TOTAL_BYTES, 485_747_865);
        assert_eq!(FILES.len(), 4);
        for file in FILES {
            assert_eq!(file.sha256.len(), 64);
            assert!(
                file.sha256
                    .bytes()
                    .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
            );
            assert!(file.bytes > 0);
        }
    }

    #[test]
    fn local_install_succeeds_and_final_folder_appears_only_at_the_end() {
        let scratch = Scratch::new("local-ok");
        let bundle = FakeBundle::new();
        let src = scratch.path().join("source");
        let dest = scratch.path().join("models").join(BUNDLE_DIR_NAME);
        bundle.write_source(&src);

        // Verify the final folder never appears while files are being copied.
        let canceled = AtomicBool::new(false);
        let downloaded = AtomicU64::new(0);
        let stage = AtomicU8::new(ModelPreparationStage::Downloading as u8);
        let mut saw_dest_before_finish = false;
        let mut files_copied = 0usize;

        let installed = install_with_fetcher(
            &bundle.files,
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
        let dest2 = scratch.path().join("models2").join(BUNDLE_DIR_NAME);
        let downloaded2 = AtomicU64::new(0);
        let stage2 = AtomicU8::new(ModelPreparationStage::Downloading as u8);
        let installed2 = install_into(
            &bundle.files,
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
        let dest = scratch.path().join("models").join(BUNDLE_DIR_NAME);
        bundle.write_source(&src);

        // Corrupt `vocab.json` while keeping the exact pinned byte length.
        let bad_vocab = vec![b'X'; bundle.payloads[2].1.len()];
        fs::write(src.join("vocab.json"), &bad_vocab).unwrap();

        let canceled = AtomicBool::new(false);
        let downloaded = AtomicU64::new(0);
        let stage = AtomicU8::new(ModelPreparationStage::Downloading as u8);
        let err = install_into(
            &bundle.files,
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
        let dest = scratch.path().join("models").join(BUNDLE_DIR_NAME);
        bundle.write_source(&dest);

        // Point Source::Local at a missing folder: if install attempted to copy,
        // it would fail with NotFound.
        let missing_src = scratch.path().join("does-not-exist");
        let canceled = AtomicBool::new(false);
        let downloaded = AtomicU64::new(0);
        let stage = AtomicU8::new(ModelPreparationStage::Downloading as u8);

        let installed = install_into(
            &bundle.files,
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
        let dest = scratch.path().join("models").join(BUNDLE_DIR_NAME);
        bundle.write_source(&src);

        let canceled = AtomicBool::new(false);
        let downloaded = AtomicU64::new(0);
        let stage = AtomicU8::new(ModelPreparationStage::Downloading as u8);
        let mut fetched = Vec::new();

        let err = install_with_fetcher(
            &bundle.files,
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
        let dest = scratch.path().join("models").join(BUNDLE_DIR_NAME);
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
        let source = resolve_source_from(None, None, None, BUNDLE_BASE_URL).unwrap();
        let Source::Remote(url) = source else {
            panic!("expected a remote export");
        };
        assert!(url.starts_with("https://huggingface.co/"));
        let revision = url.split_once("/resolve/").unwrap().1;
        assert_eq!(revision.len(), 40);
        assert!(revision.bytes().all(|b| b.is_ascii_hexdigit()));
    }

    #[test]
    #[ignore = "downloads and checks the full Nano export in a temporary directory"]
    fn hosted_nano_download() {
        let scratch = Scratch::new("hosted");
        let source = resolve_source_from(None, None, None, BUNDLE_BASE_URL).unwrap();
        let dest = scratch.path().join("nano");
        let bytes = AtomicU64::new(0);
        install_into(
            FILES,
            &source,
            &dest,
            &AtomicBool::new(false),
            &bytes,
            &AtomicU8::new(ModelPreparationStage::Downloading as u8),
        )
        .unwrap();
        assert!(is_installed_at(FILES, &dest));
        assert_eq!(bytes.load(Ordering::Relaxed), TOTAL_BYTES);
    }

    #[test]
    fn source_resolution_follows_precedence_and_errors_clearly_when_unconfigured() {
        let scratch = Scratch::new("source");
        let home = scratch.path().join("home");
        let cache = home.join(".cache").join("cohere-metal").join("nano-q8q4");
        let explicit = scratch.path().join("explicit");

        // Nothing configured and no cache directory -> clear single-sentence error.
        let err = resolve_source_from(None, Some(home.clone()), None, None).unwrap_err();
        assert!(!err.to_string().contains('\n'));
        assert!(err.to_string().contains("no download URL"));

        // Default URL used when no env or local cache exists.
        assert_eq!(
            resolve_source_from(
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
                None,
                Some(home.clone()),
                Some("https://example.invalid/env".into()),
                Some("https://example.invalid/default")
            )
            .unwrap(),
            Source::Local(cache)
        );

        // Explicit HEX_COHERE_METAL_LOCAL_BUNDLE beats the default cache.
        assert_eq!(
            resolve_source_from(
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
