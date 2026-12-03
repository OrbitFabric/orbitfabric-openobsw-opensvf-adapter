#!/usr/bin/env bash
set -euo pipefail
M="$OF_CI_ROOT/evidence/managed"
orbitfabric adapter verify "$ORBITFABRIC_ADAPTER_INSTANCE_ID" --json | tee "$M/verify-final.json"
python - "$M/verify-final.json" <<'PY'
import json,sys
r=json.load(open(sys.argv[1]))
for key in ('release_descriptor_integrity','manifest_integrity','manifest_conformance','execution_binding','backend_materialization'):
    assert r[key]['status']=='PASS',key
PY
orbitfabric adapter remove "$ORBITFABRIC_ADAPTER_INSTANCE_ID" --json | tee "$M/remove.json"
orbitfabric adapter list --json | tee "$M/final-inventory.json"
python - "$M/final-inventory.json" "$M/remove.json" "$ORBITFABRIC_ADAPTER_INSTANCE_ID" <<'PY'
import json,sys
assert json.load(open(sys.argv[1]))==[]
assert json.load(open(sys.argv[2]))['instance_id']==sys.argv[3]
PY
test ! -e "$OF_MANAGED_ROOT"
