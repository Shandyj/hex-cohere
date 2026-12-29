# Hex Metal Blood beta publisher

Use the [on-device signer and publisher](ON-DEVICE.md) for the self-signed
Blood prereleases. This page describes the separate Developer ID and
GitHub Actions route only.

**Inactive Actions template.** Nothing here registers a workflow. There is no signing
key, team configuration or owner approval in this directory. Private builds
stay offline. Keep Apple Development bundles, receipts, local test records and
all personal material off GitHub, including drafts and Actions artifacts.

This is a publisher for an already tested public distribution. The Mac owner
builds, signs with Developer ID Application, notarises, staples and tests both
packages before handing them off. GitHub signs only update metadata. It never
checks out the candidate, builds it, installs dependencies, runs its code,
imports an Apple identity or contacts the upstream release service.

## Review and activation

1. Start a **separate** review against `Shandyj/hex-cohere:cohere-dev`, the
   fork's default branch. GitHub discovers manual workflows there. Keep the
   app and this inactive source on the fork's `blood` branch. Follow the
   applicable release boundary and `.github/CODEOWNERS` review by @thdxr.
   Obtain the fork owner's approval too. Never sync upstream workflows, edit
   the Rust publisher or open an upstream release PR as part of this rollout.
2. Review the template as `.github/workflows/blood-beta.yml`. Review
   `channel.py`, `preflight.py`, `candidate.py`, `github.py` and `publisher.py`
   as regular files in `.github/release/blood-publisher/`. Keep the trusted
   copy independent of the Blood source. Review changes to these scripts,
   actions, workflow and trust anchors separately from per-release approvals.
   Check action commit IDs and validate the workflow on the target branch.
   Never run an unreviewed PR in a privileged environment.
3. Protect `cohere-dev` and `blood` with required reviews. Protect
   `blood-beta-*` tags and `blood-beta-feed` against deletion, force updates
   and unrelated writers. Allow the trusted publisher to create the release
   tag at the exact Blood commit, create the initial feed and fast-forward
   it. Confirm **immutable releases** are already supported and enabled.
   This is a repository-wide setting. Stop for separate review if enabling
   it would affect Rust. No script changes this setting. A mutable public
   release blocks the feed after publication.
4. Configure a dedicated `blood-beta-signing` environment with deployment
   restricted to the protected `cohere-dev` branch, required trusted reviewers,
   no self-approval and no bypass. Reviewers must check the workflow path,
   commit, actor and pin before allowing secret access. If these protections
   are unavailable, keep publication disabled. Provision only a new
   Blood-specific Ed25519 PKCS#8 PEM as environment secret
   `BLOOD_UPDATE_ED25519` through a separately authorised process. Never use a
   repository secret, the Rust key, an upstream key or an Apple credential.
   Keep the private key out of Git, logs, packages and artifacts.
5. In the protected script directory review `trust.json` with **exactly**
   three fields. Set `team` to the ten-character Developer ID team,
   `public_key` to the 64 lowercase hex characters of the raw Ed25519 public
   key and `first_build` to the first allocated positive public build number
   greater than existing local builds. Keep this floor fixed. The workflow
   also rejects the Rust public key. Key or team rotation needs a separate
   client migration and review.
6. Before activation verify the fork's draft access, tag creation permission
   across branches, immutable prerelease support and rulesets in an isolated
   rehearsal. Do not broaden token permissions or disable protections to
   work around failure. Confirm the client rejects invalid signatures,
   stale versions and altered assets, and installs only when idle.

## Create a candidate on the owner's Mac

Use a clean, owner-reviewed checkout at the exact fork `blood` head and a
separate trusted copy of the reviewed publisher directory with its
`trust.json`. Reconcile the source and dependency pins with the private build
record. Source metadata alone cannot prove how binaries were built. Complete
local tests, privacy and licence review, model and cleanup checks, headless
updater and restart checks and archive verification first. Keep the build
record private. Use exclusive serial execution and private temporary storage.

The public distribution must satisfy all of the following.

- `Hex Metal.app`, bundle `com.shandyj.hex-metal.blood`, executable
  `blood-hex`, increasing global decimal `CFBundleVersion` and increasing
  `CFBundleShortVersionString` in `x.y.z-beta.n.m` form. Embed
  `HexMetalChannel=blood-beta`, `HexMetalUpdateKey` matching the public
  key, `HexMetalSource` and `HexMetalTree` with full lowercase Git IDs.
- Sign all arm64 code with the same approved Developer ID team, secure
  timestamps, hardened runtime and the release entitlement set on the app.
  The required inventory covers `blood-hex`, `hex-library`, `hex-rust-view`,
  `hex-update`, `libHexCohereMetal.dylib` under `Contents/MacOS` and
  `Contents/Frameworks/libhex_dsp.dylib`. The verifier checks each identifier
  and the strict nested signature. Development, ad hoc and unstapled builds
  fail. Verify the app ticket survives ZIP extraction.
- Use `Hex-Metal-{version}-arm64.zip` with just that app, plain Unix entries,
  directories and native code 0755, other files 0644, no links or AppleDouble
  overlays. The matching signed `.dmg` contains the same app and the
  `Applications` link to `/Applications`. Notarise and staple both the app
  and DMG. Each package must be at most 512 MiB. `SHA256SUMS` has the ZIP
  then DMG, lowercase SHA-256, two spaces, basename and LF for each.
- Mac verification requires Python 3.9+, Xcode tools, Gatekeeper and
  stapler. Apple's assessments may require online services. There is no
  bypass. The offline unit tests below do not invoke them.

With `publisher` pointing at the trusted directory, `source` at the Blood
checkout root and `assets` at an absolute distribution directory, run the
following **before any upload**. Set `version` and `build` to the agreed
distribution values. Keep all variables quoted.

```sh
python3 -E -s -B "$publisher/candidate.py" --source-dir "$source" \
  --assets "$assets" --version "$version" --build "$build" inspect
```

Only after explicit owner authorisation, create a **draft prerelease** in
the fork as the owner. Use tag `blood-beta-{build}-{first 12 of source}` and
target the full source commit SHA. Leave the tag uncreated until publication.
Mark it ineligible for Latest. Upload only the two verified public packages
as owner, with no labels. Keep the numeric draft release ID and both asset
IDs. Do not upload any approval file, checksums, receipts or app profile.
The workflow may transfer those two package bytes in a publicly accessible
Actions artifact before release. Treat every uploaded byte as public.

Pin `previous` to the current full `blood-beta-feed` commit ID. Use
`initial` only for the reserved first build with no feed and no Blood tags.
Run the second pass with the same inputs. Save the output outside the
source checkout.

```sh
python3 -E -s -B "$publisher/candidate.py" --source-dir "$source" \
  --assets "$assets" --version "$version" --build "$build" pin \
  --release-id "$release_id" --zip-id "$zip_id" --dmg-id "$dmg_id" \
  --previous "$previous" > "$review_file"
```

The pin command repeats verification. It emits only a candidate record with
`approved` set to false. It never approves, signs or uploads anything.
Independently compare the draft, source, tree, build, previous pointer,
version, local test record and both IDs, sizes and hashes. In a dedicated
protected default-branch review, the owner must explicitly approve this
exact record before setting the boolean to true in
`.github/release/blood-publisher/approval.json`. Missing, unapproved,
incomplete and extra fields fail closed. Never accept dispatch-supplied
locations, digests or commands.

## Dispatch and verify

The owner starts **Hex Metal Blood beta publisher** manually from the
current `cohere-dev` head. There are no inputs, schedules, PR triggers or
automatic retries. Each job uses a fresh runner and sparse trusted checkout
at the dispatch commit with no persistent credentials. The fixed concurrency
group serialises this channel. Re-runs are refused.

1. A Linux job uses the built-in contents-write token for draft access.
   It validates the exact draft, owner, source branch head and tree,
   previous signed pointer, source ancestry and release tags. It downloads
   both assets by ID and verifies sizes, GitHub digests and local hashes.
2. A separate read-only Mac job retrieves the run-specific artifact by ID,
   rechecks both hashes and performs the full Apple preflight. It checks
   both app copies and the read-only image without launching anything.
   The output binds the verification to the reviewed record.
3. After protected environment approval a new read-only Linux job checks
   the live heads and history again. Only its signing step receives the
   Ed25519 secret. It derives the compact manifest solely from reviewed
   metadata and verifies the signature against the pinned public key.
   No package crosses this job. The only outgoing value is the signature.
4. A fresh contents-write job verifies that signature, downloads and checks
   the draft again, adds the signed pointer and `SHA256SUMS` without
   overwriting assets, and verifies all four files. It publishes the same
   release ID with `prerelease=true` and `make_latest="false"`. Only after
   immutable public readback, signature, tag and source verification does
   it create or fast-forward the isolated one-file feed. The feed commit
   has exactly the pinned predecessor or no parent for the first build.

The feed URL is
`https://raw.githubusercontent.com/Shandyj/hex-cohere/blood-beta-feed/Hex-Metal-arm64.update`.
Its bytes are 128 lowercase hex signature characters, LF, then compact
ASCII JSON including a final LF. Ed25519 covers the JSON **including** that
LF. Fields in order are `format` (`com.shandyj.hex-metal.blood.arm64.v1`),
`channel` (`blood-beta`), `build`, `tag`, `version`, `source`, `tree`,
`size` (ZIP bytes), `sha256` (ZIP) and `dmg_sha256`. The fixed download
base is `https://github.com/Shandyj/hex-cohere/releases/download/{tag}/`.
Check the served pointer and both bytes independently after propagation.
No job writes a source branch, the Rust feed or an upstream repository.

## Interrupted publication and rollback

Stop on a failure and compare the protected record, release ID, assets,
tag, feed parent and live source. A changed draft, added metadata, newer
tag, advanced feed or partially published release blocks blind retries.
Publication and advancing a branch are separate operations. If a release
exists without the matching feed, keep the old feed intact. Require a
separate reviewed recovery that verifies the existing immutable release,
exact signature and predecessor again before advancing the pointer once.
Never remove a public tag, replace assets, force a branch or lower the build
floor. A corrective release must be a tested descendant with a higher build
and version. For a local rollback quit the app first, preserve the profile
and use a verified previous signed copy and matching backup.

## Offline verification

Run serially from the Blood checkout root in the project's isolated test
environment. The first suite uses only synthetic data and mocked transport
and Apple tools. The second requires OpenSSL 3 on PATH and checks an RFC 8032
public vector, changed bytes and a bad signature. Neither suite reads a key
file, connects to GitHub, requires a real approval or runs a candidate.

```sh
python3 -E -s -B release/blood-publisher/test_publisher.py
python3 -E -s -B release/blood-publisher/test_ed25519.py
```

Use an existing `actionlint` installation to review the template offline with
`actionlint - < release/blood-publisher/blood-beta.yml.in`. These checks do
not establish GitHub configuration, a real distribution's eligibility,
Apple service availability or successful end-to-end publication.
