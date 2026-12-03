"""Select and validate the exact adapter wheel for a bounded handoff."""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import re
import sys
import tempfile
import zipfile
from email.parser import BytesParser
from pathlib import Path

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet

if __package__:
    from .check_adapter_consistency import ROOT, check, need
    from .check_product_identity import check_wheel
else:
    from check_adapter_consistency import ROOT, check, need
    from check_product_identity import check_wheel


def digest(data):
    return hashlib.sha256(data).hexdigest()


def validate(wheel, root=ROOT, expected=None):
    inventory, project, package = check(root)
    stem = project['name'].replace('-', '_') + '-' + project['version']
    need(wheel.name == stem + '-py3-none-any.whl', 'Wheel filename identity mismatch')
    need(wheel.is_file() and not wheel.is_symlink(), 'Wheel must be a regular file')
    before = wheel.read_bytes()
    sha = digest(before)
    need(expected is None or sha == expected, 'Candidate wheel digest mismatch')
    # C1 checks and C2 archive checks consume the very same captured bytes.
    with tempfile.TemporaryDirectory() as temp:
        snapshot = Path(temp) / wheel.name
        snapshot.write_bytes(before)
        need(check_wheel(snapshot, inventory, project, package) == sha,
             'Wheel snapshot identity mismatch')
    info = stem + '.dist-info/'
    with zipfile.ZipFile(io.BytesIO(before)) as z:
        names = z.namelist()
        for name in names:
            need(name.startswith((inventory['package'] + '/', info)),
                 f'Unexpected wheel member: {name}')
        metadata = BytesParser().parsebytes(z.read(info + 'METADATA'))
        expected_requirements = [Requirement(r) for r in project['dependencies']]
        for extra, requirements in project.get('optional-dependencies', {}).items():
            expected_requirements.extend(
                Requirement(f'{r}; extra == "{extra}"') for r in requirements
            )
        actual = [Requirement(r) for r in metadata.get_all('Requires-Dist', [])]
        need(
            len(actual) == len(expected_requirements) and set(actual) == set(expected_requirements),
            'Wheel dependency metadata mismatch',
        )
        extras = metadata.get_all('Provides-Extra', [])
        need(len(extras) == len(set(extras))
             and set(extras) == set(project.get('optional-dependencies', {})),
             'Wheel extras metadata mismatch')
        python = metadata.get_all('Requires-Python', [])
        need(len(python) == 1 and SpecifierSet(python[0]) ==
             SpecifierSet(project['requires-python']), 'Wheel Python constraint mismatch')
        meta = BytesParser().parsebytes(z.read(info + 'WHEEL'))
        need(meta.get_all('Wheel-Version') == ['1.0'], 'Unsupported wheel format')
        need(meta.get_all('Root-Is-Purelib') == ['true'], 'Wheel must be purelib')
        need(meta.get_all('Tag') == ['py3-none-any'], 'Wheel tag mismatch')
        record = info + 'RECORD'
        rows = list(csv.reader(io.StringIO(z.read(record).decode('utf-8'))))
        need(all(len(row) == 3 for row in rows), 'Invalid RECORD row')
        listed = [row[0] for row in rows]
        files = [n for n in names if not n.endswith('/')]
        need(len(listed) == len(set(listed)) and set(listed) == set(files),
             'Wheel RECORD inventory mismatch')
        for name, encoded, size in rows:
            if name == record:
                need(not encoded and not size, 'Invalid RECORD self entry')
                continue
            data = z.read(name)
            actual = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')
            need(encoded == 'sha256=' + actual and size == str(len(data)),
                 f'Wheel RECORD digest/size mismatch: {name}')
    need(wheel.read_bytes() == before, 'Wheel changed during validation')
    return sha, len(before), project, package


def select(directory, root=ROOT, expected=None):
    wheels = sorted(directory.glob('*.whl'))
    need(len(wheels) == 1, 'Expected exactly one candidate wheel')
    wheel = wheels[0]
    validate(wheel, root, expected)
    return wheel.resolve()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dist', type=Path, required=True)
    parser.add_argument('--sha256')
    args = parser.parse_args()
    try:
        need(args.sha256 is None or re.fullmatch('[0-9a-f]{64}', args.sha256),
             'Invalid expected SHA-256')
        print(select(args.dist, expected=args.sha256))
    except Exception as exc:
        print(f'Candidate artifact: FAIL: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
