"""Synthetic structurally complete wheel fixture; never installation evidence."""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import zipfile
from pathlib import Path

from tools.check_adapter_consistency import ROOT, check


def make_wheel(directory: Path, mutate=None):
    inventory, project, package = check(ROOT)
    stem = project['name'].replace('-', '_') + '-' + project['version']
    info = stem + '.dist-info/'
    entries = {inventory['package'] + '/' + n: (package / n).read_bytes()
               for n in inventory['package_files']}
    metadata = ['Metadata-Version: 2.1', f'Name: {project["name"]}',
                f'Version: {project["version"]}', f'Requires-Python: {project["requires-python"]}']
    metadata.extend('Requires-Dist: ' + r for r in project['dependencies'])
    for extra, requirements in project.get('optional-dependencies', {}).items():
        metadata.append('Provides-Extra: ' + extra)
        metadata.extend(f'Requires-Dist: {r}; extra == "{extra}"' for r in requirements)
    entries[info + 'METADATA'] = ('\n'.join(metadata) + '\n').encode()
    entries[info + 'WHEEL'] = b'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n'
    entries[info + 'entry_points.txt'] = ('[console_scripts]\n' + ''.join(
        f'{k} = {v}\n' for k, v in inventory['entrypoint'].items())).encode()
    if mutate:
        mutate(entries, info)
    out = io.StringIO()
    writer = csv.writer(out)
    for name, data in entries.items():
        sha = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')
        writer.writerow([name, 'sha256=' + sha, len(data)])
    writer.writerow([info + 'RECORD', '', ''])
    entries[info + 'RECORD'] = out.getvalue().encode()
    wheel = directory / (stem + '-py3-none-any.whl')
    with zipfile.ZipFile(wheel, 'w') as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return wheel
