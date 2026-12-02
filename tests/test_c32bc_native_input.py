"""C3.2B/C: real disposable Git repositories, strict byte acquisition and failure tests."""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from orbitfabric_openobsw_opensvf_adapter.adapter import (
    cli,
    core_input,
    existing_target_binding_v2,
    native_source,
)
from orbitfabric_openobsw_opensvf_adapter.adapter.model import AdapterFailure
from tests.test_existing_target_bindings import G1, FakeCore, native_fixture

native = existing_target_binding_v2


class NativeInputTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.obsw = self.root / "obsw"
        self.svf = self.root / "svf"
        self.obsw.mkdir()
        self.svf.mkdir()
        data = self.obsw / "srdb/data"
        data.mkdir(parents=True)
        for role, records in native_fixture().items():
            (data / f"{role}.yaml").write_text(yaml.safe_dump({role: records}), encoding="utf-8")
        self.parameters = data / "parameters.yaml"
        self.original = self.parameters.read_bytes()
        (self.obsw / ".gitattributes").write_text("*.yaml text eol=lf\n", encoding="utf-8")
        (self.svf / "readme").write_text("original\n", encoding="utf-8")
        for root in (self.obsw, self.svf):
            self.git(root, "init", "-q")
            self.git(root, "config", "user.name", "Fixture")
            self.git(root, "config", "user.email", "fixture@invalid")
            self.git(root, "config", "core.autocrlf", "false")
            self.git(root, "config", "core.fileMode", "true")
            self.commit(root)
        self.pins = {"openobsw_commit": native.git_head(self.obsw),
                     "opensvf_commit": native.git_head(self.svf)}
        self.profile = self.root / "profile.yaml"
        self.write_profile()
        self.core_dir = self.root / "core"
        self.core_dir.mkdir()
        self.manifest = self.core_dir / "manifest.json"
        self.manifest.write_text("{}", encoding="utf-8")
        self.fake_core = FakeCore("safe_thermal_evidence_demo")
        self.fake_core.manifest = {"kind": "orbitfabric.integration_input_set",
                                   "input_set_version": "0.1-candidate", "lint_result": "passed"}
        self.fake_core.sha256 = "f" * 64
        self.fake_core.manifest_sha256 = native.sha256(self.manifest)
        self.fake_core.verify_unchanged = mock.Mock()

    def git(self, root, *argv):
        return subprocess.check_output(["git", "-C", str(root), *argv], stderr=subprocess.STDOUT)

    def commit(self, root):
        self.git(root, "add", "-A")
        self.git(root, "commit", "-qm", "fixture")

    def write_profile(self):
        document = copy.deepcopy(G1)
        document["compatibility"] = self.pins
        self.profile.write_text(yaml.safe_dump(document), encoding="utf-8")

    def checkouts(self):
        native.verify_checkouts(self.obsw, self.svf, self.pins)

    def invoke(self, *, out=None):
        out = self.root / "output" if out is None else out
        argv = ["run", "--operation", "existing_target_bindings", "--input-set-manifest",
                str(self.manifest), "--profile", str(self.profile), "--output-dir", str(out)]
        with (
            mock.patch("orbitfabric_openobsw_opensvf_adapter.adapter."
                       "existing_target_bindings_operation.load_core_input_set",
                       return_value=self.fake_core),
            mock.patch.dict("os.environ", {"OPENOBSW_ROOT": str(self.obsw),
                                         "OPENSVF_ROOT": str(self.svf)}),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            rc = cli.main(argv)
        return rc, out, json.loads((out / "integration_result.json").read_bytes())

    def assert_failed(self, text):
        rc, out, result = self.invoke()
        self.assertEqual(rc, 1)
        self.assertEqual(result["result"], "failed")
        self.assertEqual(result["operation"]["id"], "existing_target_bindings")
        self.assertEqual(set(x.name for x in out.iterdir()), {"integration_result.json"})
        self.assertFalse(result["artifacts"] or result["mappings"] or result["evidence"])
        self.assertEqual(result["diagnostics"][0]["code"], "OFI-EXISTING-001")
        self.assertIn(text, result["diagnostics"][0]["message"])

    def test_clean_and_untracked(self):
        (self.obsw / "untracked").write_text("build output", encoding="utf-8")
        before = (self.obsw / ".git/index").read_bytes()
        self.checkouts()
        records, digests = native.load_native(self.obsw, self.pins["openobsw_commit"])
        self.assertEqual(records, native_fixture())
        self.assertEqual(digests["parameters"], hashlib.sha256(self.original).hexdigest())
        native.verify_native_inputs(self.obsw, self.svf, self.pins, digests)
        self.assertEqual(before, (self.obsw / ".git/index").read_bytes())

    def test_stat_dirty_index_preserved(self):
        # Git diff normally refreshes stat-only drift, even though content is clean.
        self.parameters.write_bytes(self.original)
        before = (self.obsw / ".git/index").read_bytes()
        self.checkouts()
        self.assertEqual(before, (self.obsw / ".git/index").read_bytes())

    def test_split_index_refused(self):
        self.git(self.obsw, "update-index", "--split-index")
        with self.assertRaisesRegex(ValueError, "split index is not supported"):
            self.checkouts()

    def test_temporary_index_outside_native_roots(self):
        # A caller must not be able to redirect temporary writes into a native root.
        with mock.patch.dict("os.environ", {"TMPDIR": str(self.obsw)}):
            with mock.patch.object(
                native_source.tempfile, "TemporaryDirectory",
                wraps=native_source.tempfile.TemporaryDirectory,
            ) as temporary:
                self.checkouts()
                for call in temporary.call_args_list:
                    self.assertEqual(call.kwargs["dir"], Path("/tmp").resolve())
        self.assertEqual(len(temporary.call_args_list), 2)

    def test_linked_worktree(self):
        linked = self.root / "linked"
        self.git(self.obsw, "worktree", "add", "--detach", str(linked))
        native.verify_checkouts(linked, self.svf, self.pins)
        self.assertEqual(
            native.load_native(linked, self.pins["openobsw_commit"])[0], native_fixture(),
        )

    def test_nested_root(self):
        with self.assertRaisesRegex(ValueError, "not the Git checkout root"):
            native.git_head(self.obsw / "srdb")

    def test_wrong_commit(self):
        self.pins["openobsw_commit"] = "0" * 40
        self.write_profile()
        self.assert_failed("source pin mismatch")

    def test_staged(self):
        self.parameters.write_bytes(self.original + b"# staged\n")
        self.git(self.obsw, "add", str(self.parameters))
        self.assert_failed("diff --cached")

    def test_unstaged(self):
        self.parameters.write_bytes(self.original + b"# unstaged\n")
        self.assert_failed("Native Git check failed (diff --no-ext-diff")

    def test_compensating_index_and_worktree(self):
        self.parameters.write_bytes(self.original + b"# staged\n")
        self.git(self.obsw, "add", str(self.parameters))
        self.parameters.write_bytes(self.original)
        self.assertEqual(self.git(self.obsw, "diff", "--name-only", "HEAD"), b"")
        self.assert_failed("diff --cached")

    def test_svf_index(self):
        p = self.svf / "readme"
        p.write_text("changed\n", encoding="utf-8")
        self.git(self.svf, "add", str(p))
        self.assert_failed("diff --cached")

    def test_svf_worktree(self):
        (self.svf / "readme").write_text("changed\n", encoding="utf-8")
        self.assert_failed("Native Git check failed (diff --no-ext-diff")

    def test_mode_drift(self):
        self.parameters.chmod(0o755)
        self.assert_failed("Native Git check failed")

    def test_hidden_index_flags(self):
        for flag, reset in (("--assume-unchanged", "--no-assume-unchanged"),
                            ("--skip-worktree", "--no-skip-worktree")):
            with self.subTest(flag=flag):
                self.git(self.obsw, "update-index", flag, str(self.parameters))
                try:
                    with self.assertRaisesRegex(ValueError, "assume-unchanged or skip-worktree"):
                        self.checkouts()
                finally:
                    self.git(self.obsw, "update-index", reset, str(self.parameters))

    def test_inherited_git_path_override_ignored(self):
        with mock.patch.dict("os.environ", {"GIT_DIR": str(self.svf / ".git"),
                                         "GIT_WORK_TREE": str(self.svf)}):
            self.checkouts()

    def test_git_clean_but_raw_bytes_different(self):
        self.parameters.write_bytes(self.original.replace(b"\n", b"\r\n"))
        self.checkouts()  # Git text normalization hides the raw byte drift.
        self.assert_failed("bytes differ from pinned Git blob")

    def test_pinned_symlink_rejected(self):
        outside = self.root / "outside.yaml"
        outside.write_bytes(self.original)
        self.parameters.unlink()
        self.parameters.symlink_to(outside)
        self.commit(self.obsw)
        self.pins["openobsw_commit"] = native.git_head(self.obsw)
        self.write_profile()
        self.checkouts()
        self.assert_failed("symlink or escaped path")

    def test_untracked_substitution(self):
        self.git(self.obsw, "rm", str(self.parameters))
        self.commit(self.obsw)
        self.parameters.write_bytes(self.original)
        self.pins["openobsw_commit"] = native.git_head(self.obsw)
        self.write_profile()
        self.checkouts()
        self.assert_failed("not uniquely tracked")

    def test_malformed_profile(self):
        self.profile.write_text("bindings: [\n", encoding="utf-8")
        self.assert_failed("Invalid YAML mapping")

    def test_duplicate_profile_key(self):
        self.profile.write_bytes(self.profile.read_bytes() + b"kind: shadow\n")
        self.assert_failed("Duplicate YAML mapping key")

    def test_nested_duplicate_profile_key(self):
        self.profile.write_bytes(self.profile.read_bytes().replace(
            b"compatibility:\n", b"compatibility:\n  openobsw_commit: shadow\n", 1))
        self.assert_failed("Duplicate YAML mapping key")

    def test_nonmapping_profile(self):
        self.profile.write_text("[]\n", encoding="utf-8")
        self.assert_failed("Expected YAML mapping")

    def test_malformed_native_documents(self):
        for i, (content, reason) in enumerate((
            (b"parameters: [\n", "Invalid YAML mapping"),
            (b"parameters: []\nparameters: []\n", "Duplicate YAML mapping key"),
            (b"parameters: [{id: 1, id: 2}]\n", "Duplicate YAML mapping key"),
            (b"[]\n", "Expected YAML mapping"),
            (b"parameters: {}\n", "native SRDB parameters invalid"),
        )):
            with self.subTest(content=content):
                self.parameters.write_bytes(content)
                self.commit(self.obsw)
                self.pins["openobsw_commit"] = native.git_head(self.obsw)
                self.write_profile()
                rc, out, result = self.invoke(out=self.root / f"case-{i}")
                self.assertEqual(rc, 1)
                self.assertEqual(set(x.name for x in out.iterdir()), {"integration_result.json"})
                self.assertIn(reason, result["diagnostics"][0]["message"])
                self.assertEqual(result["result"], "failed")
                self.assertFalse(result["artifacts"] or result["evidence"] or result["mappings"])

    def test_input_hashes_and_real_git_positive(self):
        rc, out, result = self.invoke()
        self.assertEqual(rc, 0)
        binding = json.loads((out / "existing_target_bindings.json").read_bytes())
        self.assertEqual(binding["sources"]["profile_sha256"], native.sha256(self.profile))
        self.assertEqual(result["inputs"]["profile"]["sha256"], native.sha256(self.profile))
        self.assertEqual(
            binding["sources"]["profile_schema_sha256"], native.sha256(native.SCHEMA_PATH),
        )
        self.assertEqual(binding["sources"]["native_yaml_sha256"]["parameters"],
                         hashlib.sha256(self.original).hexdigest())
        self.assertEqual(binding["sources"]["core_manifest_sha256"], native.sha256(self.manifest))
        self.assertEqual(len(binding["bindings"]), 4)

    def test_profile_drift_during_resolution(self):
        resolve = native.resolve_bindings

        def mutate(*args):
            result = resolve(*args)
            self.profile.write_bytes(self.profile.read_bytes() + b"# late edit\n")
            return result

        with mock.patch.object(native, "resolve_bindings", side_effect=mutate):
            self.assert_failed("Input changed after acquisition")

    def test_native_drift_during_resolution(self):
        resolve = native.resolve_bindings

        def mutate(*args):
            result = resolve(*args)
            self.parameters.write_bytes(self.original + b"# late edit\n")
            return result

        with mock.patch.object(native, "resolve_bindings", side_effect=mutate):
            self.assert_failed("Native Git check failed")

    def test_schema_snapshot_drift(self):
        schema = self.root / "schema.json"
        schema.write_bytes(native.SCHEMA_PATH.read_bytes())
        captured = native.load_profile(self.profile, schema, standalone=True)
        schema.write_bytes(schema.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "Input changed after acquisition"):
            captured.verify_unchanged()

    def test_native_capture_not_reparsed_from_disk(self):
        original = native_source.CapturedFile.read(self.parameters)
        self.parameters.write_bytes(b"parameters: []\n")
        document = native_source.yaml_mapping(original.data, str(original.path))
        self.assertEqual(document["parameters"], native_fixture()["parameters"])
        self.assertEqual(original.sha256, hashlib.sha256(self.original).hexdigest())
        with self.assertRaisesRegex(ValueError, "Input changed after acquisition"):
            original.verify_unchanged()


class CoreCaptureTests(unittest.TestCase):
    def test_core_surface_and_manifest_single_read_and_recheck(self):
        # Use the real loader with a synthetic Core export. Only the canonical RFC8785
        # function is substituted here; the real producer export is verified in WSL.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            mission = {"id": "fixture", "model_version": "1"}
            records = []
            for role, spec in core_input.SURFACE_SPECS.items():
                req, kind, version, identity_key, version_key = spec
                payload = {identity_key: kind, "mission": mission,
                           "result": "loaded", "entities": [], "model": {}}
                if version_key:
                    payload[version_key] = version
                path = root / f"{role}.json"
                data = json.dumps(payload).encode()
                path.write_bytes(data)
                records.append({"role": role, "requirement": req, "status": "available",
                                "kind": kind, "format_version": version, "path": path.name,
                                "sha256": hashlib.sha256(data).hexdigest()})
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({
                "kind": "orbitfabric.integration_input_set", "input_set_version": "0.1-candidate",
                "mission": mission, "load_result": "loaded", "lint_result": "passed",
                "input_set_sha256": "a" * 64, "surfaces": records,
            }), encoding="utf-8")
            manifest_digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
            with (
                mock.patch.object(core_input, "canonical_input_set_sha256", return_value="a" * 64),
                mock.patch.object(
                    core_input, "read_document", wraps=core_input.read_document,
                ) as read,
            ):
                loaded = core_input.load_core_input_set(manifest)
                self.assertEqual(read.call_count, 6)
                self.assertEqual(len(loaded.captured_files), 6)
                self.assertEqual(loaded.manifest_sha256, manifest_digest)
                loaded.verify_unchanged()
                self.assertEqual(read.call_count, 12)
                path = root / "mission_snapshot.json"
                path.write_bytes(path.read_bytes() + b"\n")
                with self.assertRaisesRegex(AdapterFailure, "Core input changed after acquisition"):
                    loaded.verify_unchanged()


if __name__ == "__main__":
    unittest.main(verbosity=2)
