#!/usr/bin/env bash
# Source from a disposable GitHub runner only, after verified canonical handoff.
set -euo pipefail
: "${OF_CI_ROOT:?}" "${OF_CANDIDATE_WHEEL:?}" "${OF_DESCRIPTOR_SHA256:?}"
export ORBITFABRIC_STATE_DIR="$OF_CI_ROOT/state"
test ! -e "$ORBITFABRIC_STATE_DIR"
mkdir -p "$OF_CI_ROOT/evidence/managed"
M="$OF_CI_ROOT/evidence/managed"
orbitfabric adapter install "$OF_CANDIDATE_DESCRIPTOR" --artifact "$OF_CANDIDATE_WHEEL" \
  --descriptor-sha256 "$OF_DESCRIPTOR_SHA256" --json | tee "$M/install.json"
export ORBITFABRIC_ADAPTER_INSTANCE_ID="$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["instance_id"])' "$M/install.json")"
export OF_MANAGED_ROOT="$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["install_root"])' "$M/install.json")"
python .github/scripts/ci_support.py verify-managed "$ORBITFABRIC_ADAPTER_INSTANCE_ID" "$OF_CANDIDATE_WHEEL" "$M/installed.json"
orbitfabric adapter verify "$ORBITFABRIC_ADAPTER_INSTANCE_ID" --json | tee "$M/verify.json"
# Host Python remains first on PATH; historical direct invocation finds the actual managed adapter.
export PATH="$PATH:$OF_MANAGED_ROOT/venv/bin"
