"""C1 contract mutation tests; ZIP and metadata fixtures are explicitly synthetic."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
import warnings
import zipfile
from pathlib import Path

from jsonschema.exceptions import SchemaError, ValidationError

from tools import check_adapter_consistency as consistency
from tools import check_product_identity as identity

ROOT = Path(__file__).resolve().parents[1]
PKG = "orbitfabric_openobsw_opensvf_adapter"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
DIST = f"orbitfabric_openobsw_opensvf_adapter-{VERSION}.dist-info"
NAME = "orbitfabric-openobsw-opensvf-adapter"
ENTRY = "orbitfabric-openobsw-opensvf"


class C1Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "product"
        self.root.mkdir()
        for path in ("src", "tools", "examples", "tests/fixtures"):
            shutil.copytree(ROOT / path, self.root / path,
                            ignore=shutil.ignore_patterns("__pycache__", ".work", "*.egg-info"))
        shutil.copy2(ROOT / "pyproject.toml", self.root)
        self.package = self.root / "src" / PKG
        self.manifest = self.package / "integration_package.json"

    def mutate(self, fn):
        payload = json.loads(self.manifest.read_text())
        fn(payload)
        self.manifest.write_text(json.dumps(payload))

    def source(self, ok=True):
        if ok:
            consistency.check(self.root)
        else:
            with self.assertRaises((ValueError, consistency.yaml.YAMLError,
                                    SchemaError, ValidationError)):
                consistency.check(self.root)

    def test_source_valid(self):
        self.source()

    def test_missing_schema(self):
        self.mutate(lambda m: m["profile_schemas"].pop())
        self.source(False)

    def test_duplicate_schema(self):
        self.mutate(lambda m: m["profile_schemas"].append(m["profile_schemas"][0]))
        self.source(False)

    def test_extra_schema(self):
        def change(m):
            m["profile_schemas"].append(dict(m["profile_schemas"][0], schema_version="other"))
        self.mutate(change)
        self.source(False)

    def test_wrong_format(self):
        self.mutate(lambda m: m["profile_schemas"][0].update(format="unknown"))
        self.source(False)

    def test_stale_digest(self):
        self.mutate(lambda m: m["profile_schemas"][0].update(sha256="0" * 64))
        self.source(False)

    def test_escaped_path(self):
        self.mutate(lambda m: m["profile_schemas"][0].update(path="../schema.json"))
        self.source(False)

    def test_compatibility(self):
        self.mutate(lambda m: m["profile_compatibility"]["profile_versions"].pop())
        self.source(False)

    def test_symlink_resource(self):
        p = self.package / "schemas/profile-0.1.schema.json"
        other = self.root / "outside.json"
        p.rename(other)
        p.symlink_to(other)
        self.source(False)

    def test_invalid_schema_with_updated_digest(self):
        p = self.package / "schemas/profile-0.1.schema.json"
        value = json.loads(p.read_text())
        value["type"] = "invalid-type"
        p.write_text(json.dumps(value))
        self.mutate(lambda m: m["profile_schemas"][0].update(
            sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
        self.source(False)

    def test_wrong_schema_version_with_updated_digest(self):
        p = self.package / "schemas/profile-0.1.schema.json"
        value = json.loads(p.read_text())
        value["properties"]["profile_version"]["const"] = "other"
        p.write_text(json.dumps(value))
        self.mutate(lambda m: m["profile_schemas"][0].update(
            sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
        self.source(False)

    def test_wrong_profile(self):
        shutil.copyfile(self.root / "examples/04-existing-target-bindings/g1-native-existing.yaml",
                        self.root / "examples/profile.yaml")
        self.source(False)

    def test_duplicate_yaml_key(self):
        p = self.root / "examples/profile.yaml"
        p.write_text(p.read_text() + "\nprofile_version: 0.1-candidate\n")
        self.source(False)

    def test_manifest_version(self):
        self.mutate(lambda m: m["adapter"].update(version="0.1.1"))
        self.source(False)

    def test_missing_plan(self):
        (self.package / "schemas/verification-projection-plan-0.1.schema.json").unlink()
        self.source(False)

    def test_wrong_schema_mirror(self):
        path = self.root / "tests/fixtures/existing_target_bindings/docs"
        (path / "existing-target-profile.schema.json").write_text("{}")
        self.source(False)

    def test_unknown_resource(self):
        (self.package / "extra.txt").write_text("unexpected")
        self.source(False)

    def wheel(self, mutation=None):
        wheel = self.root / "synthetic.whl"
        data = {PKG + "/" + p.relative_to(self.package).as_posix(): p.read_bytes()
                for p in self.package.rglob("*") if p.is_file()}
        data[DIST + "/METADATA"] = f"Name: {NAME}\nVersion: {VERSION}\n".encode()
        data[DIST + "/entry_points.txt"] = (
            f"[console_scripts]\n{ENTRY} = {PKG}.cli:main\n".encode())
        if mutation:
            mutation(data)
        with zipfile.ZipFile(wheel, "w") as z:
            for k, v in data.items():
                z.writestr(k, v)
        return wheel

    def verify_wheel(self, wheel, ok=True):
        inventory, project, package = consistency.check(self.root)
        if ok:
            identity.check_wheel(wheel, inventory, project, package)
        else:
            with self.assertRaises((ValueError, KeyError, zipfile.BadZipFile)):
                identity.check_wheel(wheel, inventory, project, package)

    def test_synthetic_zip_inventory(self):
        self.verify_wheel(self.wheel())

    def test_wheel_missing_schema(self):
        self.verify_wheel(self.wheel(lambda d: d.pop(
            PKG + "/schemas/existing-target-profile-v0.3.schema.json")), False)

    def test_wheel_same_version_altered_module(self):
        self.verify_wheel(self.wheel(lambda d: d.update({PKG + "/cli.py": b"# alternate"})), False)

    def test_wheel_wrong_entrypoint(self):
        self.verify_wheel(self.wheel(lambda d: d.update({DIST + "/entry_points.txt":
            f"[console_scripts]\n{ENTRY} = alternate:main\n".encode()})), False)

    def test_wheel_duplicate_member(self):
        wheel = self.wheel()
        with warnings.catch_warnings(), zipfile.ZipFile(wheel, "a") as z:
            warnings.simplefilter("ignore", UserWarning)
            z.writestr(PKG + "/cli.py", b"duplicate")
        self.verify_wheel(wheel, False)

    def test_wheel_wrong_metadata_version(self):
        self.verify_wheel(self.wheel(lambda d: d.update({DIST + "/METADATA":
            f"Name: {NAME}\nVersion: 0.1.1\n".encode()})), False)

    def runtime_probe(self, paths, ok=True):
        script = ("import sys; sys.path[:0] = " + repr([str(p) for p in paths]) + "; "
                  f"import {PKG} as p; assert p.__version__ == {VERSION!r}")
        run = subprocess.run([sys.executable, "-I", "-S", "-c", script],
                             capture_output=True, text=True, cwd=self.root)
        self.assertEqual(run.returncode == 0, ok, run.stdout + run.stderr)
        return run

    def dist_fixture(self, *, editable=False):
        site = self.root / "site-fixture"
        site.mkdir()
        meta = site / DIST
        meta.mkdir()
        (meta / "METADATA").write_text(f"Name: {NAME}\nVersion: {VERSION}\n")
        if editable:
            (meta / "direct_url.json").write_text(json.dumps({
                "url": self.root.as_uri(), "dir_info": {"editable": True}}))
        else:
            shutil.copytree(self.package, site / PKG)
            (meta / "RECORD").write_text(f"{PKG}/__init__.py,,\n")
        return site

    def test_no_install_explicit_failure(self):
        result = self.runtime_probe([self.package.parent], False)
        self.assertIn("Install the adapter wheel", result.stderr)

    def test_editable_metadata_fixture(self):
        self.runtime_probe([self.package.parent, self.dist_fixture(editable=True)])

    def test_wheel_metadata_fixture(self):
        self.runtime_probe([self.dist_fixture()])

    def test_shadowed_source_rejected(self):
        result = self.runtime_probe([self.package.parent, self.dist_fixture()], False)
        self.assertIn("does not match installed distribution origin", result.stderr)

    def test_stale_editable_metadata(self):
        site = self.dist_fixture(editable=True)
        (site / DIST / "METADATA").write_text(f"Name: {NAME}\nVersion: 0.1.1\n")
        result = self.runtime_probe([self.package.parent, site], False)
        self.assertIn("metadata is stale", result.stderr)


if __name__ == "__main__":
    unittest.main()
