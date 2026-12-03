#!/usr/bin/env bash
set -euo pipefail

if [[ "${GITHUB_ACTIONS:-}" != "true" && "${1:-}" != "--local" ]]; then
  echo "This is the CI release-proof control. Use tools/build_release_bundle.py for local release construction." >&2
  exit 2
fi

root="${GITHUB_WORKSPACE:?GITHUB_WORKSPACE is required}"
work="${RELEASE_PROOF_WORK:-/tmp/orbitfabric-openobsw-opensvf-release-proof}"
if [[ "${1:-}" == "--local" ]]; then
  : "${RELEASE_PROOF_WORK:?Local proof needs a fresh explicit work path}"
fi
export RELEASE_PROOF_WORK="$work"
state="$work/state"
evidence="$work/evidence"
wheelhouse="$work/wheelhouse"
release_dir="$work/release"
publisher_release_dir="$work/publisher-release"

export ORBITFABRIC_STATE_DIR="$state"

test ! -e "$work"
mkdir -p "$evidence" "$wheelhouse" "$release_dir" "$publisher_release_dir"

cd "$root"
wheel="$(python tools/candidate_artifact.py --dist "${CANDIDATE_DIR:?}" \
  --sha256 "${CANDIDATE_SHA256:?}")"

python tools/build_release_bundle.py \
  --wheel "$wheel" \
  --expected-wheel-sha256 "$CANDIDATE_SHA256" \
  --authority github.com/OrbitFabric \
  --publisher orbitfabric \
  --name openobsw-opensvf \
  --output-dir "$release_dir"

descriptor="$release_dir/adapter-release.json"
lock="$release_dir/adapter-project-lock.json"

python - <<PY
from orbitfabric.adapter_manager import ProjectLockService
from orbitfabric.conformance.adapter_release import load_release_descriptor

release = load_release_descriptor("$descriptor")
assert release["source_coordinate"] == {
    "authority": "github.com/OrbitFabric",
    "publisher": "orbitfabric",
    "name": "openobsw-opensvf",
}
import tomllib
from pathlib import Path
assert release["release_version"] == tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
assert release["artifacts"][0]["sha256"] == "$CANDIDATE_SHA256"
ProjectLockService().load("$lock")
PY

cp "$descriptor" "$evidence/adapter-release.json"
cp "$lock" "$evidence/adapter-project-lock.json"
cp "$release_dir/SHA256SUMS" "$evidence/SHA256SUMS"

python tools/build_release_bundle.py \
  --wheel "$wheel" \
  --expected-wheel-sha256 "$CANDIDATE_SHA256" \
  --authority github.com/OrbitFabric \
  --publisher orbitfabric \
  --name openobsw-opensvf \
  --release-only \
  --output-dir "$publisher_release_dir"

test -f "$publisher_release_dir/adapter-release.json"
test -f "$publisher_release_dir/SHA256SUMS"
test ! -e "$publisher_release_dir/adapter-project-lock.json"

python - <<PY
from pathlib import Path

from orbitfabric.conformance.adapter_release import load_release_descriptor

release_dir = Path("$publisher_release_dir")
release = load_release_descriptor(release_dir / "adapter-release.json")
assert release["source_coordinate"] == {
    "authority": "github.com/OrbitFabric",
    "publisher": "orbitfabric",
    "name": "openobsw-opensvf",
}
import tomllib
from pathlib import Path
assert release["release_version"] == tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
assert release["artifacts"][0]["sha256"] == "$CANDIDATE_SHA256"

lines = (release_dir / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
assert len(lines) == 2
assert any(line.endswith("  " + Path("$wheel").name) for line in lines)
assert any(line.endswith("  adapter-release.json") for line in lines)
PY

mkdir -p "$evidence/publisher-release"
cp "$wheel" "$evidence/$(basename "$wheel")"
cp src/*/integration_package.json "$evidence/integration_package.json"
(cd "$evidence" && sha256sum -c SHA256SUMS)
cp "$publisher_release_dir/adapter-release.json" "$evidence/publisher-release/adapter-release.json"
cp "$publisher_release_dir/SHA256SUMS" "$evidence/publisher-release/SHA256SUMS"
cp "$wheel" "$evidence/publisher-release/$(basename "$wheel")"

(cd "$evidence/publisher-release" && sha256sum -c SHA256SUMS)

if [[ -n "${OF_CI_MANAGED_LINKS:-}" ]]; then
  cp -a "$OF_CI_MANAGED_LINKS/." "$wheelhouse/"
else
  python -m pip download --dest "$wheelhouse" "$wheel"
  python -m pip download --dest "$wheelhouse" "hatchling>=1.24"
fi
export PIP_NO_INDEX=1
export PIP_FIND_LINKS="$wheelhouse"

set +e
orbitfabric adapter lock check "$lock" --json > "$evidence/before-check.json"
before_status=$?
set -e
test "$before_status" -ne 0

python - <<'PY'
import json
import os
from pathlib import Path

report = json.loads(
    (Path(os.environ["RELEASE_PROOF_WORK"]) / "evidence/before-check.json").read_text()
)
assert report["status"] == "NOT_SATISFIED"
assert report["adapters"][0]["status"] == "MISSING"
PY

orbitfabric adapter lock install "$lock" \
  --source-coordinate "github.com/OrbitFabric:orbitfabric/openobsw-opensvf" \
  --release-descriptor "$descriptor" \
  --artifact "$wheel" \
  --json | tee "$evidence/install-from-lock.json"

python - <<'PY' > "$work/install-env"
import json
import os
from pathlib import Path

report = json.loads(
    (Path(os.environ["RELEASE_PROOF_WORK"]) / "evidence/install-from-lock.json").read_text()
)
assert report["before_status"] == "MISSING"
assert report["action"] == "INSTALLED"
assert report["after_status"] == "MATCH"
assert report["installed_instance_id"]
print("INSTANCE_ID=" + report["installed_instance_id"])
PY
source "$work/install-env"
if [[ -n "${OF_CI_ROOT:-}" ]]; then
  python "$root/.github/scripts/ci_support.py" verify-managed "$INSTANCE_ID" "$wheel" "$evidence/managed-install.json"
fi

orbitfabric adapter lock check "$lock" --json | tee "$evidence/after-check.json"
python - <<'PY'
import json
import os
from pathlib import Path

report = json.loads(
    (Path(os.environ["RELEASE_PROOF_WORK"]) / "evidence/after-check.json").read_text()
)
assert report["status"] == "MATCH"
assert report["adapters"][0]["status"] == "MATCH"
PY

orbitfabric adapter lock install "$lock" \
  --source-coordinate "github.com/OrbitFabric:orbitfabric/openobsw-opensvf" \
  --release-descriptor "$descriptor" \
  --artifact "$wheel" \
  --json | tee "$evidence/second-install-from-lock.json"
python - <<'PY'
import json
import os
from pathlib import Path

report = json.loads(
    (Path(os.environ["RELEASE_PROOF_WORK"]) / "evidence/second-install-from-lock.json").read_text()
)
assert report["before_status"] == "MATCH"
assert report["action"] == "NOOP"
assert report["after_status"] == "MATCH"
assert report["installed_instance_id"] is None
PY

orbitfabric adapter verify "$INSTANCE_ID" --json | tee "$evidence/verify.json"
orbitfabric adapter remove "$INSTANCE_ID" --json | tee "$evidence/remove.json"
orbitfabric adapter list --json | tee "$evidence/final-inventory.json"

python - <<'PY'
import json
import os
from pathlib import Path

inventory = json.loads(
    (Path(os.environ["RELEASE_PROOF_WORK"]) / "evidence/final-inventory.json").read_text()
)
assert inventory == []
PY

unset PIP_NO_INDEX
unset PIP_FIND_LINKS
