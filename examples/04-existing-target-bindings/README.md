# Example 04 - Reusing existing native SRDB targets

Requires the new adapter version (`0.1.2.dev0` development tree). This example verifies read-only bindings and does not execute a SIL campaign.

This folder has two independent, declarative binding profiles consumed by the *same* `existing_target_bindings` operation:

| Profile | Model (Core Input Set required) | Native targets |
| --- | --- | --- |
| `g1-native-existing.yaml` | `safe_thermal_evidence_demo` | 4: temperature, mode, thermal-limit event, SAFE-entry event |
| `power-native-existing.yaml` | `reference_power_monitor_demo` | 2: 3.3V rail and its power fault |

For the reviewed qualification path, use the exact Core Integration Input Set and
profile from the separately admitted semantic oracle archive. Its frozen Core
producer and source digests are part of the proof; do not silently substitute a
new export. The reusable operation does not implement the PoC's three-verdict policy.

Reference invocation (requires the matching installed adapter version):

```bash
export OPENOBSW_ROOT=/exact/clean/pinned/openobsw
export OPENSVF_ROOT=/exact/clean/pinned/opensvf
python tools/guarded_execution/supported_runner.py \
  --lane power --instance "$ORBITFABRIC_ADAPTER_INSTANCE_ID" \
  --state-root "$MANAGER_STATE" --workspace "$ATTEMPT_WORKSPACE" \
  --output "$ATTEMPT_WORKSPACE/power-attempt" \
  --core-manifest "$ORACLE_ROOT/reference/power/core/integration_input_manifest.json" \
  --profile "$ORACLE_ROOT/reference/power/profile-v03.yaml" \
  --wheel "$CANDIDATE_WHEEL" --wheel-sha "$ADMITTED_WHEEL_SHA" \
  --descriptor-sha "$ADMITTED_DESCRIPTOR_SHA" \
  --oracle-archive "$ORACLE_ZIP" --oracle-root "$ORACLE_ROOT"
```

Run from the adapter repository with the pinned Core host environment and a
separate Manager-managed instance; all paths and admitted hashes must be supplied
explicitly. `ATTEMPT_WORKSPACE` exists and `power-attempt` must be absent. Use the
same recipe for `g1` with its reference profile and input set. See the
[guard instructions](../../tools/guarded_execution/README.md). Only exit zero and
a current `GUARDED_EXECUTION_PASS` admit the result. Raw Manager execution is not
the supported qualification path.

Expected artifacts:

- `integration_result.json`: Core-conformant, with operation, binding mappings, artifact digest and provenance.
- `existing_target_bindings.json`: verified native identity, representation and observation metadata; `no_new_allocations: true`.

The Power Monitoring model is a distinct **binding qualification**, not a second live host-SIL campaign. Use R1-06's archived host-SIL evidence for the G1 example only. The v0.3 profiles pin native commits, not the former adapter base commit. Use only a newly identified candidate wheel and fresh output paths outside all input/native roots. Historical replay evidence remains separate from the current binding result.
