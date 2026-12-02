"""Bounded C1 source/wheel/installation identity checks (not release validation)."""

from __future__ import annotations

import argparse
import ast
import configparser
import hashlib
import importlib
import importlib.metadata
import importlib.resources
import importlib.util
import json
import stat
import subprocess
import sys
import sysconfig
import zipfile
from email.parser import BytesParser
from pathlib import Path

if __package__:
    from .check_adapter_consistency import ROOT, check, need, safe_file, unique_set
else:
    from check_adapter_consistency import ROOT, check, need, safe_file, unique_set


def check_wheel(wheel, inventory, project, package):
    prefix = inventory["package"] + "/"
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        need(len(names) == len(set(names)), "Duplicate wheel member")
        for item in archive.infolist():
            parts = item.filename.rstrip("/").split("/")
            need(not any(p in ("", ".", "..") for p in parts)
                 and "\\" not in item.filename, "Unsafe wheel path")
            need(not stat.S_ISLNK(item.external_attr >> 16), "Symlink wheel member")
        need(archive.testzip() is None, "Wheel CRC failure")
        members = [n[len(prefix):] for n in names if n.startswith(prefix)
                   and not n.endswith("/")]
        unique_set(members, inventory["package_files"], "Wheel package inventory")
        for relative in members:
            need(archive.read(prefix + relative) == safe_file(package, relative).read_bytes(),
                 f"Wheel/source bytes differ: {relative}")
        metadata = [n for n in names if n.endswith(".dist-info/METADATA")]
        need(len(metadata) == 1, "Ambiguous wheel METADATA")
        meta = BytesParser().parsebytes(archive.read(metadata[0]))
        need(meta.get_all("Name") == [project["name"]], "Wheel distribution name mismatch")
        need(meta.get_all("Version") == [project["version"]], "Wheel version mismatch")
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read_string(archive.read(metadata[0].removesuffix("METADATA")
                                     + "entry_points.txt").decode())
        need(dict(cfg["console_scripts"]) == inventory["entrypoint"], "Wheel entrypoint mismatch")
    return hashlib.sha256(wheel.read_bytes()).hexdigest()


def check_installed(inventory, project, package, *, editable=False, wheel_digest=None):
    distributions = list(importlib.metadata.distributions(name=project["name"]))
    need(len(distributions) == 1, "Ambiguous or missing installed distribution")
    dist = distributions[0]
    need(dist.version == project["version"], "Installed metadata version mismatch")
    direct = json.loads(dist.read_text("direct_url.json") or "{}")
    need(bool(direct.get("dir_info", {}).get("editable")) == editable,
         "Unexpected editable/wheel installation mode")
    module = importlib.import_module(inventory["package"])
    origin = Path(module.__file__).resolve().parent
    if editable:
        need(origin == package.resolve(), "Wrong editable source origin")
    else:
        site = Path(sysconfig.get_path("purelib")).resolve()
        need(origin == site / inventory["package"], "Wrong installed package origin")
        need(origin != package.resolve(), "Source checkout shadows wheel")
        need(direct.get("archive_info", {}).get("hashes", {}).get("sha256") == wheel_digest,
             "Installed wheel receipt digest mismatch")
        members = {str(f): f for f in (dist.files or ())}
        for relative in inventory["package_files"]:
            name = inventory["package"] + "/" + relative
            need(name in members and Path(dist.locate_file(members[name])).resolve()
                 == origin / relative, f"Installed distribution does not own: {relative}")
    need(module.__version__ == project["version"], "Public runtime version mismatch")
    model = importlib.import_module(inventory["package"] + ".adapter.model")
    need(model.ADAPTER_VERSION == project["version"], "Model runtime version mismatch")
    need(Path(model.__file__).resolve() == origin / "adapter/model.py", "Wrong model origin")
    result_module = importlib.import_module(inventory["package"] + ".adapter.result")
    failure = model.AdapterFailure("C1-PROBE", "input_compatibility", "identity probe")
    result = result_module.failed_result("project", failure)
    need(result["adapter"]["version"] == project["version"], "Result version mismatch")
    paths = [p.relative_to(origin).as_posix() for p in origin.rglob("*")
             if (p.is_file() or p.is_symlink()) and "__pycache__" not in p.parts]
    unique_set(paths, inventory["package_files"], "Installed package inventory")
    resources = importlib.resources.files(module)
    for relative in paths:
        expected = safe_file(package, relative).read_bytes()
        need(safe_file(origin, relative).read_bytes() == expected,
             f"Installed/source bytes differ: {relative}")
        need(resources.joinpath(*relative.split("/")).read_bytes() == expected,
             f"Runtime resource mismatch: {relative}")
        if relative.endswith(".py"):
            dotted = relative.removesuffix(".py").replace("/", ".")
            dotted = dotted.removesuffix(".__init__")
            name = inventory["package"] if dotted == "__init__" else (
                inventory["package"] + "." + dotted
            )
            spec = importlib.util.find_spec(name)
            need(spec is not None and spec.origin is not None
                 and Path(spec.origin).resolve() == origin / relative,
                 f"Module resolution mismatch: {relative}")
    entries = [e for e in dist.entry_points if e.group == "console_scripts"]
    need(len(entries) == len(inventory["entrypoint"])
         and {e.name: e.value for e in entries} == inventory["entrypoint"],
         "Installed entrypoint mismatch")
    for entry in entries:
        target = entry.load()
        target_module = importlib.import_module(entry.module)
        need(callable(target) and Path(target_module.__file__).resolve() == origin / "cli.py",
             "Wrong entrypoint module origin")
        launcher = Path(sysconfig.get_path("scripts")) / entry.name
        need(launcher.is_file(), "Installed executable missing")
        # Linux pip-generated launcher: verify it imports the declared target.
        tree = ast.parse(launcher.read_text(encoding="utf-8"))
        need(any(isinstance(n, ast.ImportFrom) and n.module == entry.module
                 and any(a.name == entry.attr for a in n.names) for n in ast.walk(tree)),
             "Installed executable target mismatch")
        subprocess.run([str(launcher), "--help"], check=True, stdout=subprocess.DEVNULL)
    return str(origin)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--editable", action="store_true")
    args = parser.parse_args()
    try:
        need(not (args.installed and args.editable), "Select exactly one installation mode")
        need(not args.installed or args.wheel is not None, "Installed proof requires wheel")
        inventory, project, package = check(args.root.resolve())
        digest = None
        if args.wheel:
            digest = check_wheel(args.wheel, inventory, project, package)
            print("Wheel identity SHA256:", digest)
        if args.installed or args.editable:
            print("Verified import origin:", check_installed(inventory, project, package,
                                                             editable=args.editable,
                                                             wheel_digest=digest))
    except Exception as exc:
        print(f"Product identity: FAIL: {exc}", file=sys.stderr)
        return 1
    print("Product identity: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
