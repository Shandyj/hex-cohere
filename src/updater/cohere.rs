//! Signed GitHub Releases feed for numbered Apple Silicon Hex-Cohere-Metal builds.
//! Only the trusted publisher has the private key. No channel, host, target
//! path or public key can be selected by settings or by an unsigned response.
use super::{
    AdoptOutcome, MANIFEST_TIMEOUT, Method, Phase, RESTART_MANIFEST_TIMEOUT, Shared, StagedUpdate,
    lock, platform, protocol, transport, updates_dir,
};
use color_eyre::eyre::{Result, WrapErr, ensure, eyre};
use ed25519_dalek::{Signature, VerifyingKey};
use std::time::Instant;

const ROOT: &str = "https://github.com/Shandyj/hex-cohere/releases";
const PUBLIC_KEY: &str = include_str!("cohere.pub");

pub(super) fn running_build() -> Option<u64> {
    if !crate::app_paths::is_macos_test_build() || crate::app_paths::is_local_build() {
        return None;
    }
    option_env!("HEX_COHERE_BUILD")?
        .parse()
        .ok()
        .filter(|n| *n > 0)
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Manifest {
    format: String,
    build: u64,
    tag: String,
    version: String,
    size: u64,
    sha256: String,
    dmg_sha256: String,
}

fn decode<const N: usize>(hex: &str) -> Result<[u8; N]> {
    ensure!(hex.len() == N * 2 && hex.is_ascii(), "invalid hex length");
    let mut bytes = [0; N];
    for (i, byte) in bytes.iter_mut().enumerate() {
        *byte = u8::from_str_radix(&hex[i * 2..i * 2 + 2], 16)?;
    }
    Ok(bytes)
}

impl Manifest {
    fn verified(text: &str, key: &[u8; 32]) -> Result<Self> {
        let (signature, json) = text
            .split_once('\n')
            .ok_or_else(|| eyre!("missing signature"))?;
        VerifyingKey::from_bytes(key)?
            .verify_strict(json.as_bytes(), &Signature::from_bytes(&decode(signature)?))
            .wrap_err("invalid Hex-Cohere-Metal release signature")?;
        let m: Self = serde_json::from_str(json)?;
        ensure!(
            m.format == "anomaly.hex.test.arm64.v1" && m.build > 0,
            "wrong update target"
        );
        ensure!(
            m.tag.starts_with("cohere-")
                && protocol::is_version_name(&m.tag)
                && protocol::is_version_name(&m.version),
            "invalid release name"
        );
        ensure!((1..=2_147_483_647).contains(&m.size), "invalid ZIP size");
        decode::<32>(&m.sha256)?;
        decode::<32>(&m.dmg_sha256)?;
        Ok(m)
    }

    fn asset(&self, ext: &str) -> String {
        format!("{ROOT}/download/{}/Hex-Cohere-Metal-arm64.{ext}", self.tag)
    }

    fn newer(&self, running: u64, staged: Option<u64>) -> bool {
        self.build > running.max(staged.unwrap_or(0))
    }
}

pub(super) fn check(
    shared: &Shared,
    method: &Method,
    cache: &mut transport::ManifestCache,
    staged: Option<&StagedUpdate>,
    restarting: bool,
    running: u64,
) -> Result<Phase> {
    let dir = updates_dir()?;
    let agent = transport::user_agent("cohere", crate::VERSION);
    lock(&shared.core).last_check = Some(("cohere".into(), Instant::now()));
    let timeout = if restarting {
        RESTART_MANIFEST_TIMEOUT
    } else {
        MANIFEST_TIMEOUT
    };
    let text = cache.fetch(
        &format!("{ROOT}/latest/download/Hex-Cohere-Metal-arm64.update"),
        &agent,
        &dir,
        timeout,
    )?;
    let m = Manifest::verified(&text, &decode(PUBLIC_KEY.trim())?)?;
    // The upstream version can be identical for several successive builds.
    let staged_build = staged.map(|s| s.version.parse::<u64>()).transpose()?;
    if !m.newer(running, staged_build) {
        if staged.is_some() {
            return Ok(Phase::Staged);
        }
        transport::prune(&dir, None);
        return Ok(Phase::Idle);
    }
    if !matches!(method, Method::Direct { .. }) {
        return Ok(Phase::Available(super::Available::Download {
            url: m.asset("dmg"),
        }));
    }
    let target = protocol::Target {
        url: m.asset("zip"),
        size: m.size,
        sha256: m.sha256,
    };
    lock(&shared.core).begin_download();
    transport::prune(&dir, Some(&target.sha256));
    let archive = transport::download(&target.url, &agent, &target, &dir, Some(&shared.canceled))?;
    let staged = platform::stage_cohere(&archive, &m.version, m.build)?;
    let outcome = lock(&shared.core).adopt_staged(
        StagedUpdate {
            staged: staged.clone(),
            sha256: target.sha256,
            version: m.build.to_string(),
        },
        crate::desktop::process_exit::quitting(),
    );
    if let AdoptOutcome::Discarded(next) = outcome {
        platform::discard(&staged);
        return Ok(next);
    }
    platform::remove_superseded(&staged);
    Ok(Phase::Staged)
}

#[cfg(test)]
mod tests {
    use super::*;
    use ed25519_dalek::{Signer, SigningKey};

    fn sign(key: &SigningKey, value: &serde_json::Value) -> String {
        let json = format!("{value}\n");
        let signature = key.sign(json.as_bytes()).to_bytes();
        let hex = signature
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect::<String>();
        format!("{hex}\n{json}")
    }

    #[test]
    fn only_newer_authenticated_releases_with_safe_names_are_accepted() {
        let key = SigningKey::from_bytes(&[42; 32]);
        let public = key.verifying_key().to_bytes();
        let mut value = serde_json::json!({
            "format":"anomaly.hex.test.arm64.v1", "build":8, "tag":"cohere-abc",
            "version":"3.8.1", "size":100, "sha256":"a".repeat(64), "dmg_sha256":"b".repeat(64)
        });
        let signed = sign(&key, &value);
        let m = Manifest::verified(&signed, &public).unwrap();
        assert!(m.newer(7, None));
        assert!(!m.newer(8, None));
        assert!(!m.newer(9, None));
        assert!(!m.newer(7, Some(9)));
        assert_eq!(
            m.asset("zip"),
            format!("{ROOT}/download/cohere-abc/Hex-Cohere-Metal-arm64.zip")
        );
        assert!(Manifest::verified(&signed, &decode(PUBLIC_KEY.trim()).unwrap()).is_err());
        assert!(Manifest::verified(&signed.replace("100", "101"), &public).is_err());
        assert!(Manifest::verified("unsigned", &public).is_err());
        for (field, bad) in [
            ("tag", "cohere-../evil"),
            ("version", ".."),
            ("format", "anomaly.hex"),
            ("sha256", "abc"),
            ("dmg_sha256", "invalid"),
        ] {
            let original = value[field].take();
            value[field] = bad.into();
            assert!(Manifest::verified(&sign(&key, &value), &public).is_err());
            value[field] = original;
        }
    }
}
