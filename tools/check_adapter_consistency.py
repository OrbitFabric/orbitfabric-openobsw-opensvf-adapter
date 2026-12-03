"""Validate the reviewed source contract without importing the adapter."""

from __future__ import annotations

import hashlib
import json
import sys
import tomllib
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
DRAFT = "https://json-schema.org/draft/2020-12/schema"


def need(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        need(key not in result, f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_pairs)


def safe_file(root: Path, relative: str) -> Path:
    path = root / relative
    parts = relative.split("/")
    need(not any(p in ("", ".", "..") for p in parts) and "\\" not in relative,
         f"Unsafe relative path: {relative}")
    need(path.resolve().is_relative_to(root.resolve()), f"Escaped path: {relative}")
    for i in range(1, len(parts) + 1):
        need(not root.joinpath(*parts[:i]).is_symlink(), f"Symlink path: {relative}")
    need(path.is_file(), f"Missing file: {relative}")
    return path


class UniqueLoader(yaml.SafeLoader):
    pass


def unique_mapping(loader, node):
    loader.flatten_mapping(node)
    return unique_pairs((loader.construct_object(k), loader.construct_object(v))
                        for k, v in node.value)


UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)


def local_refs(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ("$ref", "$dynamicRef"):
                need(isinstance(item, str) and item.startswith("#/"), "Nonlocal schema ref")
            local_refs(item)
    elif isinstance(value, list):
        for item in value:
            local_refs(item)


def schema_at(package, relative):
    schema = load_json(safe_file(package, relative))
    need(schema.get("$schema") == DRAFT, f"Wrong schema dialect: {relative}")
    local_refs(schema)
    Draft202012Validator.check_schema(schema)
    return schema


def unique_set(items, expected, label):
    need(isinstance(items, list) and len(items) == len(set(items))
         and set(items) == set(expected), f"{label}: missing, extra or duplicate entries")


def check(root: Path = ROOT):
    inventory = load_json(root / "tools/product_inventory.json")
    package = root / "src" / inventory["package"]
    need(not package.is_symlink(), "Symlink package root")
    paths = [p.relative_to(package).as_posix() for p in package.rglob("*")
             if (p.is_file() or p.is_symlink()) and "__pycache__" not in p.parts]
    unique_set(paths, inventory["package_files"], "Source package inventory")
    for relative in paths:
        safe_file(package, relative)
    manifests = list((root / "src").glob("*/integration_package.json"))
    need(manifests == [package / "integration_package.json"], "Ambiguous manifest")
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    manifest = load_json(package / "integration_package.json")
    need(project["name"] == inventory["distribution"], "Distribution name mismatch")
    need(project["version"] == manifest["adapter"]["version"], "Product version mismatch")
    need(manifest["integration"]["id"] == manifest["adapter"]["id"]
         == inventory["integration_id"], "Integration identity mismatch")
    need(project["scripts"] == inventory["entrypoint"], "Entrypoint mismatch")
    need(manifest["execution"]["argv_prefix"] == list(inventory["entrypoint"]),
         "Manifest execution endpoint mismatch")
    operations = inventory["operations"]
    unique_set([x["id"] for x in manifest["operations"]], operations, "Operations")
    mapping = inventory["profile_schemas"]
    need(set(operations.values()) == set(mapping), "Operation/schema inventory mismatch")
    unique_set(manifest["profile_compatibility"]["profile_versions"], mapping,
               "Compatible versions")
    entries = manifest["profile_schemas"]
    unique_set([e["schema_version"] for e in entries], mapping, "Profile schema versions")
    unique_set([e["path"] for e in entries], mapping.values(), "Profile schema paths")
    schemas = {}
    for entry in entries:
        version, relative = entry["schema_version"], entry["path"]
        need(relative == mapping[version], "Schema path/version association mismatch")
        need(entry["format"] == "json-schema-2020-12", "Unsupported schema format")
        path = safe_file(package, relative)
        need(hashlib.sha256(path.read_bytes()).hexdigest() == entry["sha256"],
             f"Profile schema digest mismatch: {relative}")
        schema = schema_at(package, relative)
        need(schema["properties"]["profile_version"]["const"] == version,
             "Schema profile_version mismatch")
        need(schema["properties"]["integration"]["properties"]["id"]["const"]
             == inventory["integration_id"], "Schema integration.id mismatch")
        schemas[version] = schema
    need(inventory["plan_schema"] not in mapping.values(), "Plan schema is not a profile")
    schema_at(package, inventory["plan_schema"])
    for relative, mapped_operations in inventory["profiles"].items():
        profile = yaml.load(safe_file(root, relative).read_text(encoding="utf-8"),
                            Loader=UniqueLoader)
        versions = {operations[operation] for operation in mapped_operations}
        need(len(versions) == 1, f"Ambiguous operation/profile association: {relative}")
        version = versions.pop()
        Draft202012Validator(schemas[version]).validate(profile)
        for other, schema in schemas.items():
            if other != version:
                need(not Draft202012Validator(schema).is_valid(profile),
                     f"Ambiguous profile acceptance: {relative}")
    for relative, schema_path in inventory["schema_mirrors"].items():
        need(safe_file(root, relative).read_bytes() == safe_file(package, schema_path).read_bytes(),
             f"Fixture schema mirror mismatch: {relative}")
    return inventory, project, package


def main() -> int:
    try:
        check()
    except Exception as exc:
        print(f"Adapter consistency: FAIL: {exc}", file=sys.stderr)
        return 1
    print("Adapter consistency: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
