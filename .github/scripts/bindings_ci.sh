#!/usr/bin/env bash
set -euo pipefail
: "${ORBITFABRIC_QUALIFICATION_ORACLE_URL:?Reviewed external oracle URL not configured}"
: "${OF_CI_ROOT:?}"
ROOT="$OF_CI_ROOT"
ORACLE="$ROOT/R108C31B_SEMANTIC_ORACLE.zip"
ORACLE_ROOT="$ROOT/R108C31B_SEMANTIC_ORACLE"
curl --fail --location --proto '=https' --proto-redir '=https' --silent --show-error \
  --output "$ORACLE" "$ORBITFABRIC_QUALIFICATION_ORACLE_URL"
printf '%s  %s\n' '69becd5feb19e28c202b1747951ffdefc4986a9e52e7bdde346d62dc21f30fc1' "$ORACLE" | sha256sum -c -
python - "$ORACLE" "$ROOT" <<'PY'
import sys,zipfile
with zipfile.ZipFile(sys.argv[1]) as z: z.extractall(sys.argv[2])
PY
source .github/scripts/managed_install.sh
export OPENOBSW_ROOT="$GITHUB_WORKSPACE/_openobsw" OPENSVF_ROOT="$GITHUB_WORKSPACE/_opensvf"
test "$(git -C "$OPENOBSW_ROOT" rev-parse HEAD)" = 'a4c56715cbf57e34d7812b71a4d5f32cf9285b18'
test "$(git -C "$OPENSVF_ROOT" rev-parse HEAD)" = '9bf3f3a29696f695a6406080ad4436cb4a5154fc'
python .github/scripts/guard_controls.py
python .github/scripts/historical_yaml_negative.py
python .github/scripts/native_input_negative.py --workspace "$ROOT" --wheel "$OF_CANDIDATE_WHEEL" \
  --wheel-sha "$CANDIDATE_SHA256" --oracle "$ORACLE_ROOT" --host "$(command -v python)" \
  --entry "$OF_MANAGED_ROOT/venv/bin/orbitfabric-openobsw-opensvf" \
  --manifest "$(python -c 'import json,sys;print(json.load(open(sys.argv[1]))["manifest_path"])' "$ROOT/evidence/managed/install.json")" \
  --openobsw "$OPENOBSW_ROOT" --opensvf "$OPENSVF_ROOT" --consumer "$ROOT"
source .github/scripts/managed_remove.sh
python .github/scripts/ci_support.py gate bindings-n1 "$ROOT/receipts/g1.json" "$ROOT/attempts/g1" "$ROOT/attempts/g1-cli-repeat" "$ROOT/attempts/fresh-malformed" "$ROOT/receipts" "$ROOT/guard-fixture-tests.log" "$ROOT/oracle-tests.log" "$ROOT/native-before.json" "$ROOT/native-after.json" "$ROOT/evidence/managed"
python .github/scripts/ci_support.py gate bindings-n2 "$ROOT/receipts/power.json" "$ROOT/attempts/power" "$ROOT/evidence/managed"
python .github/scripts/ci_support.py gate installed-negative "$ROOT/historical-yaml-negative" "$ROOT/input-integrity-proof/input-integrity-receipt.json" "$ROOT/input-integrity-proof/logs" "$ROOT/input-integrity-proof/cases" "$ROOT/evidence/managed"
