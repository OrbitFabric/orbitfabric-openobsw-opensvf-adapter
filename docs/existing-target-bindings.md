# Existing Native Target Bindings

This operation is new in the development tree preparing version 0.1.2. It is not available in published v0.1.1.

## Problem and contract

The existing `project` operation creates additive mission C/SRDB resources. Some missions instead need to associate OrbitFabric Core entities with **already existing** target-native SRDB parameter and event definitions. Re-allocating them would cause collisions or misleading duplicate semantics.

`existing_target_bindings` is a distinct, read-only adapter operation. It consumes a coherent Core Integration Input Set, a separate target-specific binding profile, and exact existing OpenOBSW/OpenSVF checkout identities. Its output is `existing_target_bindings.json` plus a Core-conformant `integration_result.json`. No new SRDB allocation, flight implementation, telemetry injection, or campaign generation is performed.

The `integration_package.json` registers the operation with zero additional operation inputs under the Core `0.2-candidate` contract. **Important:** at this maturity, the Core operation-input schema permits only one optional `scenario` role. It does *not* permit inventing `native_sources` as an extra role.

## Profile

The separate profile format is defined by the packaged schema:

```text
src/orbitfabric_openobsw_opensvf_adapter/schemas/existing-target-profile-v0.3.schema.json
```

Its kind is `orbitfabric.openobsw_opensvf.existing_target_binding_profile`, version `0.3-existing-target-candidate` (profile instances `0.2.0`). The prior
v0.2 schema is not accepted by this candidate. The profile pins native commits,
not an adapter base commit. Binding artifact version is `r1.08-candidate`;
adapter identity is established by the identified wheel and actual module digests. See `examples/04-existing-target-bindings/` for the two test profiles.

Each binding names a Core source and a native target. A scalar verification can bind native type, unit/linear conversion, PTC/PFC, a limit and Core FDIR fault semantics. An enum binding checks the full Core label-to-native-code mapping. An event binding checks service/subtype, severity mapping, auxiliary data and SAFE trigger. For telemetry, HK membership, byte width and payload offset are derived from the native SRDB.

A reviewer-authored profile asserts the *intended* semantic equivalence. Automated structural matching does not prove that the two systems measure the same real physical signal.

## Supported installed execution

Use the supported host runner for the two admitted G1/Power examples. It is not part
of the adapter wheel. Obtain the reviewed external oracle pack and verify its SHA-256
before extracting it; see `tools/guarded_execution/README.md`. The host runs pinned
Core and the Manager-managed instance is separate. Supply externally admitted wheel
and descriptor digests, exact native roots, and an existing exclusive attempt workspace.

```bash
export OPENOBSW_ROOT=/absolute/path/to/exact/pinned/openobsw
export OPENSVF_ROOT=/absolute/path/to/exact/pinned/opensvf

python tools/guarded_execution/supported_runner.py \
  --lane power --instance "$ORBITFABRIC_ADAPTER_INSTANCE_ID" \
  --state-root "$MANAGER_STATE" --workspace "$ATTEMPT_WORKSPACE" \
  --output "$ATTEMPT_WORKSPACE/power-attempt" \
  --core-manifest "$CORE_MANIFEST" --profile "$POWER_PROFILE" \
  --wheel "$CANDIDATE_WHEEL" --wheel-sha "$ADMITTED_WHEEL_SHA" \
  --descriptor-sha "$ADMITTED_DESCRIPTOR_SHA" \
  --oracle-archive "$ORACLE_ZIP" --oracle-root "$EXTRACTED_ORACLE_ROOT"
```

Only a current `GUARDED_EXECUTION_PASS` receipt with exit zero admits the attempt.
The frozen oracle covers only the reviewed profiles, not arbitrary future missions.

Both native roots must be clean Git worktrees at the commits declared in the profile. The process environment is the adapter-specific source-selection convention. It remains a candidate interface, not a new generic Core operation-input role. Its scope and pins are explicit.

The operation must refuse missing native roots, commit drift, dirty tracked sources, incompatible semantic mapping and unsupported profile shape. Use a fresh, exclusive output path outside all input/native roots. The adapter entrypoint rejects occupied destinations before reset or parsing, stages the binding, checks the artifact digest, and publishes the result last. The host guard admits the two reviewed reference lanes. Raw Core Manager remains outside that protection and may create output parents before dispatch or report a stale result after refusal. The consolidated qualification workflow checks these properties. Its first remote execution remains pending. Successful binding is **not** an authorization to leave SAFE or proof of original wire-TM custody.

## Proof and limitations

The R1-06 unified local replay built a candidate wheel and Release Descriptor, installed it with Adapter Manager in an isolated `local.lab` state, verified all five Manager dimensions, executed two independent Core Mission Models, checked resulting bindings (4 G1, 2 power), passed 27 synthetic adapter tests and produced a conformant failed Integration Result for a deliberately corrupted target ID. Its experiment-side reader separately executed adapter-bound live S12/HK1/HK3/S5 control. The experiment's three-valued readiness policy is **not part of this adapter**.

The operation has not been through the full adapter product CI, public release and independent greenfield acceptance. Existing `project` and `verification_projection` operations retain their already-published compatibility boundaries; this candidate does not widen them.

### Native input integrity

The resolved roots must be the actual Git checkout top levels (linked worktrees are
allowed). Both pins and both tracked comparisons (index against HEAD, and working
tree against index) are checked before and after binding resolution. Git diff
checks use a private copy of the ordinary index outside the native roots so that
stat-cache refresh cannot modify the original. Split indexes are not admitted by
this controlled Linux lane. Hidden index
entries (`assume-unchanged` or `skip-worktree`) are refused. Unrelated untracked build
files do not constitute a dirty tracked checkout. Git selection environment variables
are ignored by the read-only checkout checks; a controlled Linux checkout is required.

The three consumed OpenOBSW SRDB files must be regular tracked files, at the exact
pinned path and mode, and their raw bytes must match the pinned Git blobs. Byte-changing
line conversion or filters are refused, not normalized. Profiles and native YAML
must be mappings with unique keys (including nested keys); malformed YAML and invalid
native document shapes are refused. Profile, schema and native digests identify the
same captured bytes used for parsing. Core manifest and surface parsing uses the same
bytes as their digest checks. A bounded recheck detects relevant input drift before
artifact generation. On a fresh writable output, invalid binding inputs produce a
failed Integration Result, not a binding artifact. These are engineering custody
checks on controlled filesystems, not an adversarial race/security guarantee.
