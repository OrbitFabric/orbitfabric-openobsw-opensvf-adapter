"""Read-only Git and byte acquisition for the pinned native binding lane."""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .io import UniqueKeyLoader


@dataclass(frozen=True)
class CapturedFile:
    path: Path
    data: bytes

    @classmethod
    def read(cls, path: Path) -> CapturedFile:
        if not path.is_file():
            raise ValueError(f"Expected regular input file: {path}")
        return cls(path, path.read_bytes())

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    def verify_unchanged(self) -> None:
        if not self.path.is_file() or self.path.read_bytes() != self.data:
            raise ValueError(f"Input changed after acquisition: {self.path}")


def yaml_mapping(data: bytes, label: str) -> dict[str, Any]:
    try:
        value = yaml.load(data.decode("utf-8"), Loader=UniqueKeyLoader)
    except (yaml.YAMLError, UnicodeError, ValueError, TypeError, RecursionError) as exc:
        raise ValueError(f"Invalid YAML mapping {label}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"Expected YAML mapping: {label}")
    return value


def _git(root: Path, *argv: str, index: Path | None = None) -> bytes:
    # Do not let an inherited GIT_DIR/INDEX/WORK_TREE override the selected checkout.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1")
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    command = ["git", "-C", str(root), "-c", "core.fileMode=true",
               "-c", "diff.autoRefreshIndex=true", "-c", "core.fsmonitor=false"]
    if index is not None:
        command.extend(("-c", "core.splitIndex=false"))
    cp = subprocess.run(
        [*command, *argv],
        env=env,
        capture_output=True,
        check=False,
    )
    if cp.returncode:
        detail = cp.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"Native Git check failed ({' '.join(argv)}): {root}: {detail}")
    return cp.stdout


def git_head(root: Path) -> str:
    if not root.is_dir():
        raise ValueError(f"Native source checkout missing: {root}")
    top = Path(os.fsdecode(_git(root, "rev-parse", "--show-toplevel").rstrip(b"\n")))
    if top.resolve() != root.resolve():
        raise ValueError(f"Native source path is not the Git checkout root: {root}")
    return _git(root, "rev-parse", "--verify", "HEAD").decode("ascii").strip()


def git_clean(root: Path) -> None:
    # Git diff may refresh stat information even when tracked bytes are unchanged.
    # Compare through a private index, not the native repository's index.
    if _git(root, "rev-parse", "--shared-index-path").strip():
        raise ValueError(f"Native split index is not supported by this controlled lane: {root}")
    raw_path = _git(root, "rev-parse", "--path-format=absolute", "--git-path", "index")
    actual_index = Path(os.fsdecode(raw_path.rstrip(b"\n")))
    captured = actual_index.read_bytes()
    options = ("--no-ext-diff", "--no-textconv", "--ignore-submodules=none", "--exit-code")
    # The supported native qualification lane is Linux. Do not honor a TMPDIR
    # that could point inside either native repository.
    temp_root = Path("/tmp").resolve()
    protected = [root.resolve()]
    for key in ("OPENOBSW_ROOT", "OPENSVF_ROOT"):
        value = os.environ.get(key, "").strip()
        if value:
            protected.append(Path(value).expanduser().resolve())
    if any(temp_root.is_relative_to(path) for path in protected):
        raise ValueError("Temporary Git index would be inside a protected native root")
    with tempfile.TemporaryDirectory(
        prefix="orbitfabric-native-index-", dir=temp_root,
    ) as temporary:
        index = Path(temporary) / "index"
        index.write_bytes(captured)
        _git(root, "diff", "--cached", *options, "HEAD", "--", index=index)
        entries = _git(root, "ls-files", "-v", "-z", index=index).split(b"\0")
        if any(entry and (entry[:1].islower() or entry[:1] == b"S") for entry in entries):
            raise ValueError(
                f"Native index contains assume-unchanged or skip-worktree entries: {root}"
            )
        _git(root, "diff", *options, "--", index=index)
    if actual_index.read_bytes() != captured:
        raise ValueError(f"Native index changed during verification: {root}")


def read_tracked_file(root: Path, commit: str, relative: str) -> CapturedFile:
    root = root.resolve()
    path = root / relative
    if path.resolve(strict=True) != path:
        raise ValueError(f"Native file has symlink or escaped path: {path}")
    mode = path.lstat().st_mode
    if not stat.S_ISREG(mode):
        raise ValueError(f"Native file is not regular: {path}")
    tree = _git(root, "ls-tree", "-z", commit, "--", relative)
    entries = tree.split(b"\0")
    if len(entries) != 2 or not entries[0] or entries[1]:
        raise ValueError(f"Native file is not uniquely tracked in pinned tree: {path}")
    metadata, name = entries[0].split(b"\t", 1)
    git_mode, kind, oid = metadata.split()
    expected_mode = b"100755" if mode & stat.S_IXUSR else b"100644"
    if name != relative.encode("utf-8") or kind != b"blob" or git_mode != expected_mode:
        raise ValueError(f"Native file mode/path is not the pinned regular Git blob: {path}")
    captured = CapturedFile.read(path)
    if captured.data != _git(root, "cat-file", "blob", oid.decode("ascii")):
        raise ValueError(f"Native file bytes differ from pinned Git blob: {path}")
    return captured
