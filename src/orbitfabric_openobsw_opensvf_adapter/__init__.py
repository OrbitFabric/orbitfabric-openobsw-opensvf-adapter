"""OrbitFabric adapter for OpenOBSW/OpenSVF integration."""

import json
import tomllib
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from urllib.parse import unquote, urlsplit


def _installed_version() -> str:
    name = "orbitfabric-openobsw-opensvf-adapter"
    package = Path(__file__).resolve().parent
    try:
        dist = distribution(name)
    except PackageNotFoundError as exc:
        raise ImportError("Install the adapter wheel or use an explicit editable install") from exc
    direct = json.loads(dist.read_text("direct_url.json") or "{}")
    if direct.get("dir_info", {}).get("editable") is True:
        url = urlsplit(direct["url"])
        if url.scheme != "file" or url.netloc not in ("", "localhost"):
            raise ImportError("Unsupported editable adapter origin")
        root = Path(unquote(url.path)).resolve()
        if package != root / "src" / package.name:
            raise ImportError("Adapter import does not match editable distribution origin")
        project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        if project["name"] != name or project["version"] != dist.version:
            raise ImportError("Editable adapter metadata is stale; reinstall the adapter")
    else:
        member = f"{package.name}/__init__.py"
        matches = [p for p in (dist.files or ()) if str(p) == member]
        if (
            len(matches) != 1
            or Path(dist.locate_file(matches[0])).resolve() != Path(__file__).resolve()
        ):
            raise ImportError("Adapter import does not match installed distribution origin")
    manifest = json.loads((package / "integration_package.json").read_text(encoding="utf-8"))
    if manifest["adapter"]["version"] != dist.version:
        raise ImportError("Adapter manifest and distribution versions differ")
    return dist.version


__version__ = _installed_version()
