# On-device Blood releases

A public prerelease contains exactly five files. The arm64 DMG and ZIP contain
the same app. The remaining files are SHA256SUMS, blood-beta.pub and
Hex-Metal-arm64.update. The app certificate and Ed25519 manifest key are
separate and stay on the owner's Mac. Only the public certificate, public key
and signatures travel with the release. The Apple Development app and all
personal material stay private. Apple has not notarised the public app.

Build 4 is the first manually installed copy with the Blood verifier. Before
installing, compare the public certificate SHA-256 with the trusted digest in
[blood-identity.json](blood-identity.json) and verify the installer checksums.
For example, from the release checkout, verify a downloaded ZIP in temporary
storage without opening the app. Supply its absolute path as ZIP.

```sh
tmp="$(mktemp -d)"
ditto -x -k "$ZIP" "$tmp"
app="$tmp/Hex Metal.app"
codesign --verify --strict --deep "$app"
codesign -d --extract-certificates="$tmp/leaf" "$app"
shasum -a 256 "$tmp/leaf0"
```

## Owner procedure

Use an isolated environment and the serial compute lock throughout all build,
test, signing, publication and cleanup phases. Never send an unverified
candidate, a private receipt or a signing key to GitHub. Keep credentials
out of the build environment. Only the owner publisher needs GitHub access.
The private identity directory is outside the checkout, mode 0700, and holds
app.pem, app.crt and blood-beta-ed25519.pem, each mode 0600. Keep it backed
up securely and separate from all release scratch space. Never regenerate a
missing key as part of a release.

Use OpenSSL 3 from Homebrew and the
[rcodesign 0.29.0 universal archive](https://github.com/indygreg/apple-platform-rs/releases/tag/apple-codesign%2F0.29.0).
Its SHA-256 is d98372d5524226ccf9dc0eda03d4e4f5826182dabb2fc3f2bd303ed9113a748d.
Verify before extracting the executable into .toolchain/hex-metal-codesign-0.29.0/.
The package script checks its digest and disables external timestamping.

1. Test and review the clean local Blood checkout. Review its complete changes
   from the last public source, including paths, notices, new dependencies,
   update behaviour and workflow files. Use a public snapshot commit with
   exactly the reviewed tree, descending only from the preceding public
   blood commit. Use the owner no-reply author. Never push private ancestry.
2. Set source to the snapshot's full SHA, keys to the protected directory,
   detector to the verified Silero file and out to a new absolute private
   directory. Run each command separately under the lock. The output folder
   also holds sensitive local verification records.
3. After the archive checks, advance only the public blood branch to the
   snapshot using a regular fast-forward. Recheck the public SHA, tree,
   policy and release notes. Invoke the owner publisher without --publish
   first. It makes no changes to GitHub. Append --publish only for the actual
   verified release. Use the repository owner's authenticated GitHub CLI.

```sh
./scripts/build-cohere.sh
python3 -B scripts/package-cohere.py app --output "$out" --silero "$detector" --identity-dir "$keys" --blood-release "$source"
app="$out/Hex Metal.app"
"$app/Contents/MacOS/blood-hex" --verify-updater
"$app/Contents/MacOS/blood-hex" --verify-metal-runtime
python3 -B scripts/package-cohere.py archive --output "$out" --identity-dir "$keys" --blood-release "$source"
./scripts/verify-metal-release.sh "$app" "$out"/Hex-Metal-*-arm64.zip
export PATH="/opt/homebrew/opt/openssl@3/bin:$PATH"
python3 -E -s -B release/blood-publisher/on_device.py --source "$source" --assets "$out" --identity-dir "$keys"
```

Each tag includes the build number and source prefix. Publishing uses a draft,
verifies the exact files, then publishes as a prerelease outside Latest. It
checks the public files again before advancing blood-beta-feed without force.
The feed holds one Ed25519-signed pointer. The publisher never changes the
Rust feeds, repository-wide release settings, Actions secrets or workflows.
The GitHub release itself can be mutable. The client independently verifies
the signed pointer, version, build, ZIP length and digest, code signatures
and the pinned certificate before installing.

After propagation, run the actual reader against GitHub, then clean only
the matching stage and disposable compiler objects inside the release job.

```sh
./scripts/verify-metal-release.sh "$app" --github
python3 -B scripts/clean-metal-stage.py --output "$out" --compiler-caches --apply
```

Without --apply the cleaner only reports its plan. It keeps installers,
verification files, logs, models, profiles, toolchains and the Blood store.
On an interruption stop and review the tag, draft, asset IDs, public bytes
and feed predecessor. Never overwrite an asset, force a branch, blindly
retry publication or lower the version. If the feed has not advanced,
existing clients remain on the prior verified release. For recovery use a
higher verified release or the saved previous installer and profile backup.
