//! Signed GitHub Releases feed for numbered Apple Silicon Hex-Cohere-Metal builds.
//! A saved channel selects one of two fixed feeds. The signed tag binds the
//! release to that channel, including for an explicitly confirmed downgrade.
use super::{
    AdoptOutcome, MANIFEST_TIMEOUT, Method, Phase, RESTART_MANIFEST_TIMEOUT, Shared, StagedUpdate,
    lock, platform, protocol, transport, updates_dir,
};
use super::{AppSettings, Available, Core, UpdateChannel, build_channel};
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
    fn verified(text: &str, key: &[u8; 32], channel: UpdateChannel) -> Result<Self> {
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
            m.tag.starts_with(&format!("cohere-{}-", channel.name()))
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

    fn decision(
        &self,
        running: u64,
        staged: Option<u64>,
        switching: bool,
        confirmed: Option<&str>,
    ) -> Action {
        if let Some(build) = staged
            && (switching || self.build <= build)
        {
            // A confirmed switch is bound to the exact ZIP. Never silently
            // replace it during the final check before restart.
            return Action::Keep;
        }
        if switching {
            if confirmed != Some(self.sha256.as_str()) {
                return Action::Confirm;
            }
        } else if self.build <= running {
            return Action::Current;
        }
        Action::Download
    }
}

#[derive(Debug, Eq, PartialEq)]
enum Action {
    Current,
    Keep,
    Confirm,
    Download,
}

fn selected() -> UpdateChannel {
    AppSettings::saved_update_channel().unwrap_or_else(build_channel)
}

fn feed(channel: UpdateChannel) -> &'static str {
    match channel {
        UpdateChannel::Stable => {
            "https://github.com/Shandyj/hex-cohere/releases/latest/download/Hex-Cohere-Metal-arm64.update"
        }
        UpdateChannel::Dev => {
            "https://raw.githubusercontent.com/Shandyj/hex-cohere/cohere-dev-feed/Hex-Cohere-Metal-arm64.update"
        }
    }
}

fn staged_build(version: &str, channel: UpdateChannel) -> Option<u64> {
    let (name, number) = version.split_once('-')?;
    if name != channel.name() {
        return None;
    }
    number.parse().ok()
}

// Recheck even on quit or failed restart checks. A preference change during
// download must never install the previously selected channel.
pub(super) fn discard_unselected(core: &mut Core) {
    if running_build().is_some()
        && let Some(staged) = core.staged.as_ref()
        && staged_build(&staged.version, selected()).is_none()
        && let Some(staged) = core.staged.take()
    {
        platform::discard(&staged.staged);
        core.notes = None;
    }
}

pub(super) fn check(
    shared: &Shared,
    method: &Method,
    cache: &mut transport::ManifestCache,
    staged: Option<&StagedUpdate>,
    restarting: bool,
    running: u64,
    confirmed_switch: Option<&str>,
) -> Result<Phase> {
    let channel = selected();
    let switching = channel != build_channel();
    let prior = staged.and_then(|s| staged_build(&s.version, channel));
    if staged.is_some() && prior.is_none() {
        discard_unselected(&mut lock(&shared.core));
    }
    let dir = updates_dir()?;
    let agent = transport::user_agent(build_channel().name(), crate::VERSION);
    lock(&shared.core).last_check = Some((channel.name().into(), Instant::now()));
    let timeout = if restarting {
        RESTART_MANIFEST_TIMEOUT
    } else {
        MANIFEST_TIMEOUT
    };
    let text = cache.fetch(feed(channel), &agent, &dir, timeout)?;
    let m = Manifest::verified(&text, &decode(PUBLIC_KEY.trim())?, channel)?;
    let direct = matches!(method, Method::Direct { .. });
    match m.decision(running, prior, switching, confirmed_switch) {
        Action::Keep => return Ok(Phase::Staged),
        Action::Current => {
            transport::prune(&dir, None);
            return Ok(Phase::Idle);
        }
        _ if !direct => {
            return Ok(Phase::Available(Available::Download {
                url: m.asset("dmg"),
            }));
        }
        Action::Confirm => {
            return Ok(Phase::Available(Available::Switch {
                channel: channel.name().into(),
                version: format!("{} ({})", m.version, m.build),
                sha256: m.sha256,
            }));
        }
        Action::Download => {}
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
    if selected() != channel {
        platform::discard(&staged);
        return Ok(Phase::Idle);
    }
    let outcome = lock(&shared.core).adopt_staged(
        StagedUpdate {
            staged: staged.clone(),
            sha256: target.sha256,
            version: format!("{}-{}", channel.name(), m.build),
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
            "format":"anomaly.hex.test.arm64.v1", "build":8, "tag":"cohere-stable-abc",
            "version":"3.8.1", "size":100, "sha256":"a".repeat(64), "dmg_sha256":"b".repeat(64)
        });
        let signed = sign(&key, &value);
        let channel = UpdateChannel::Stable;
        let m = Manifest::verified(&signed, &public, channel).unwrap();
        assert!(Manifest::verified(&signed, &public, UpdateChannel::Dev).is_err());
        let mut dev = value.clone();
        dev["tag"] = serde_json::json!("cohere-dev-abc");
        let signed_dev = sign(&key, &dev);
        assert!(Manifest::verified(&signed_dev, &public, UpdateChannel::Dev).is_ok());
        assert!(Manifest::verified(&signed_dev, &public, channel).is_err());
        assert_eq!(m.decision(7, None, false, None), Action::Download);
        assert_eq!(m.decision(8, None, false, None), Action::Current);
        assert_eq!(m.decision(9, None, false, Some(&m.sha256)), Action::Current);
        assert_eq!(m.decision(7, Some(9), false, None), Action::Keep);
        assert_eq!(m.decision(9, None, true, None), Action::Confirm);
        assert_eq!(m.decision(7, None, true, Some("stale")), Action::Confirm);
        assert_eq!(m.decision(9, None, true, Some(&m.sha256)), Action::Download);
        assert_eq!(m.decision(9, Some(7), true, None), Action::Keep);
        assert_eq!(staged_build("stable-8", channel), Some(8));
        assert_eq!(staged_build("dev-8", channel), None);
        assert_ne!(feed(channel), feed(UpdateChannel::Dev));
        assert_eq!(
            m.asset("zip"),
            format!("{ROOT}/download/cohere-stable-abc/Hex-Cohere-Metal-arm64.zip")
        );
        assert!(Manifest::verified(&signed, &decode(PUBLIC_KEY.trim()).unwrap(), channel).is_err());
        assert!(Manifest::verified(&signed.replace("100", "101"), &public, channel).is_err());
        assert!(Manifest::verified("unsigned", &public, channel).is_err());
        for (field, bad) in [
            ("tag", "cohere-stable-../evil"),
            ("version", ".."),
            ("format", "anomaly.hex"),
            ("sha256", "abc"),
            ("dmg_sha256", "invalid"),
        ] {
            let original = value[field].take();
            value[field] = bad.into();
            assert!(Manifest::verified(&sign(&key, &value), &public, channel).is_err());
            value[field] = original;
        }
    }
}
