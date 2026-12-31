#!/usr/bin/env python3
"""Read-only verification of deployed revision, backend sources and frontend assets.

Run from a clean checkout: python scripts/verify_deployment.py --expected-revision SHA
The private frontend build manifest is never served from the web root.
No environment values, credentials or business records are printed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

BACKEND_PATHS = ['backend/app', 'backend/alembic', 'backend/requirements.txt',
                 'backend/run_migrations.py']
PRODUCTION_PATHS = [*BACKEND_PATHS, 'backend/Dockerfile', 'backend/.dockerignore',
                    'frontend', 'docker-compose.yml', 'docker-compose.public.yml', 'scripts/verify_deployment.py']
SOURCE_DIRECTORIES = {'src', 'public', 'scripts'}
SOURCE_FILES = {'index.html', 'nginx.conf', 'Dockerfile', '.dockerignore'}
SOURCE_PATTERN = re.compile(r'(?:package.*\.json|tsconfig.*\.json|vite\.config\.ts)')
DIGEST_PATTERN = re.compile(r'[0-9a-f]{64}')
REVISION_PATTERN = re.compile(r'[0-9a-f]{40}')
MAX_MANIFEST_BYTES = 4 * 1024 * 1024

# Print only the three fields required for verification, never the full inspect.
INSPECT_FORMAT = ('{"revision":{{json (index .Config.Labels "org.opencontainers.image.revision")}},'
                  '"running":{{json .State.Running}},"image_id":{{json .Image}}}')

BACKEND_HASH_CODE = """import hashlib,json
from pathlib import Path
root=Path('/app')
hashes={}
def add(path):
 if path.is_symlink() or not path.is_file(): raise ValueError('Invalid source file')
 hashes[path.relative_to(root).as_posix()]=hashlib.sha256(path.read_bytes()).hexdigest()
for name in ['app','alembic']:
 base=root/name
 if base.is_symlink() or not base.is_dir(): raise ValueError('Invalid source directory')
 for path in sorted(base.rglob('*')):
  if '__pycache__' in path.parts or path.suffix in {'.pyc','.pyo'}: continue
  if path.is_symlink(): raise ValueError('Source symlink')
  if path.is_file(): add(path)
for name in ['requirements.txt','run_migrations.py']: add(root/name)
print(json.dumps(hashes))
"""
# BusyBox in nginx:alpine supplies find and sha256sum; no runtime Python needed.
# Also reject symlinks (including links to directories) instead of following them.
FRONTEND_HASH_SCRIPT = """set -eu
cd /usr/share/nginx/html
if [ -n "$(find . -type l -print)" ]; then exit 3; fi
find . -type f -exec sha256sum '{}' '+'
"""


def command(args, *, cwd):
    return subprocess.check_output(args, cwd=cwd, text=True, timeout=30,
                                   stderr=subprocess.DEVNULL).rstrip('\n')


def validate_path(name):
    if not isinstance(name, str) or not name or '\\' in name or any(ord(c) < 32 for c in name):
        raise ValueError('Invalid manifest path')
    path = PurePosixPath(name)
    if not path.parts or path.is_absolute() or name != path.as_posix() or any(p in {'.', '..'} for p in path.parts):
        raise ValueError('Invalid manifest path')
    return name


def validate_hashes(value):
    if not isinstance(value, dict) or not value:
        raise ValueError('Empty or invalid hash map')
    for name, digest in value.items():
        validate_path(name)
        if not isinstance(digest, str) or not DIGEST_PATTERN.fullmatch(digest):
            raise ValueError('Invalid source digest')
    return value


def frontend_source(name):
    parts = PurePosixPath(name).parts
    return (len(parts) > 1 and parts[0] in SOURCE_DIRECTORIES) or (
        len(parts) == 1 and (name in SOURCE_FILES or SOURCE_PATTERN.fullmatch(name) is not None))


def compare_hashes(expected, actual):
    validate_hashes(expected)
    validate_hashes(actual)
    return {
        'checked': len(expected),
        'missing': sorted(expected.keys() - actual.keys()),
        'extra': sorted(actual.keys() - expected.keys()),
        'mismatches': sorted(name for name in expected.keys() & actual.keys()
                             if expected[name] != actual[name]),
    }


def hashes_match(result):
    return not any(result[name] for name in ('missing', 'extra', 'mismatches'))


def parse_asset_hashes(raw):
    actual = {}
    for line in raw.splitlines():
        match = re.fullmatch(r'([0-9a-f]{64})  \./(.+)', line)
        if not match:
            raise ValueError('Invalid deployed asset hash')
        digest, name = match.groups()
        validate_path(name)
        if name in actual:
            raise ValueError('Duplicate deployed asset path')
        actual[name] = digest
    return validate_hashes(actual)


def parse_manifest(raw):
    if len(raw.encode('utf-8')) > MAX_MANIFEST_BYTES:
        raise ValueError('Build manifest too large')
    def unique_object(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError('Duplicate manifest key')
            value[key] = item
        return value
    manifest = json.loads(raw, object_pairs_hook=unique_object)
    if not isinstance(manifest, dict) or manifest.get('schema_version') != 1:
        raise ValueError('Unsupported build manifest')
    if not isinstance(manifest.get('revision'), str) or not REVISION_PATTERN.fullmatch(manifest['revision']):
        raise ValueError('Invalid manifest revision')
    validate_hashes(manifest.get('sources'))
    validate_hashes(manifest.get('assets'))
    if any(not frontend_source(name) for name in manifest['sources']):
        raise ValueError('Unexpected source scope')
    if 'index.html' not in manifest['assets']:
        raise ValueError('Built index.html missing')
    return manifest


def tracked_hashes(root, paths, *, strip_prefix, select=None):
    names = command(['git', 'ls-files', '-z', '--', *paths], cwd=root).split('\0')
    hashes = {}
    for filename in names:
        if not filename:
            continue
        name = filename.removeprefix(strip_prefix)
        validate_path(name)
        if select is not None and not select(name):
            continue
        path = root / filename
        if path.is_symlink() or not path.is_file():
            raise ValueError('Missing or non-regular tracked file')
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return validate_hashes(hashes)


def verify(root, expected, backend, frontend, *, expected_backend_revision=None):
    head = command(['git', 'rev-parse', 'HEAD'], cwd=root)
    expected = expected or head
    if not REVISION_PATTERN.fullmatch(expected):
        raise ValueError('Expected revision must be a full lowercase Git SHA')
    backend_revision = expected_backend_revision or expected
    if not REVISION_PATTERN.fullmatch(backend_revision):
        raise ValueError('Expected backend revision must be a full lowercase Git SHA')
    report = {'expected_revision': expected, 'checkout_revision': head,
              'expected_backend_revision': backend_revision,
              'checkout_matches': head == expected, 'containers': {}, 'ok': False}
    dirty = command(['git', 'status', '--porcelain', '--untracked-files=all', '--',
                     *PRODUCTION_PATHS], cwd=root)
    report['uncommitted_production_changes'] = dirty.splitlines() if dirty else []
    # Refuse before reading container state: clean files from another commit are
    # not evidence for the explicitly requested release.
    if head != expected or dirty:
        return report

    backend_hashes = tracked_hashes(root, BACKEND_PATHS, strip_prefix='backend/')
    frontend_hashes = tracked_hashes(root, ['frontend'], strip_prefix='frontend/', select=frontend_source)
    for role, container in [('backend', backend), ('frontend', frontend)]:
        revision = backend_revision if role == 'backend' else expected
        inspected = json.loads(command(['docker', 'inspect', '--format', INSPECT_FORMAT, container], cwd=root))
        report['containers'][role] = {
            'name': container, 'image_id': inspected['image_id'], 'revision': inspected['revision'],
            'running': inspected['running'], 'revision_matches': inspected['revision'] == revision,
        }
    actual_backend = json.loads(command(['docker', 'exec', backend, 'python', '-c', BACKEND_HASH_CODE], cwd=root))
    report['backend_sources'] = compare_hashes(backend_hashes, actual_backend)
    # head bounds the only JSON file read from the frontend container.
    raw_manifest = command(['docker', 'exec', frontend, 'head', '-c', str(MAX_MANIFEST_BYTES + 1),
                            '/etc/mnemox-build-manifest.json'], cwd=root)
    manifest = parse_manifest(raw_manifest)
    actual_assets = parse_asset_hashes(command(
        ['docker', 'exec', frontend, 'sh', '-c', FRONTEND_HASH_SCRIPT], cwd=root))
    nginx_hash = command(['docker', 'exec', frontend, 'sha256sum',
                          '/etc/nginx/conf.d/default.conf'], cwd=root).split()
    if len(nginx_hash) != 2 or not DIGEST_PATTERN.fullmatch(nginx_hash[0]):
        raise ValueError('Invalid deployed nginx configuration digest')
    report['frontend_nginx_config_matches'] = nginx_hash[0] == frontend_hashes['nginx.conf']
    report['frontend_manifest_revision_matches'] = manifest['revision'] == expected
    report['frontend_sources'] = compare_hashes(frontend_hashes, manifest['sources'])
    report['frontend_assets'] = compare_hashes(manifest['assets'], actual_assets)
    report['ok'] = (
        all(item['running'] is True and item['revision_matches'] for item in report['containers'].values())
        and report['frontend_manifest_revision_matches']
        and report['frontend_nginx_config_matches']
        and all(hashes_match(report[section]) for section in
                ['backend_sources', 'frontend_sources', 'frontend_assets'])
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected-revision')
    parser.add_argument('--expected-backend-revision',
                        help='Explicit retained backend revision for frontend-only releases; backend sources must still match the checkout')
    parser.add_argument('--backend', default='mnemox-backend-1')
    parser.add_argument('--frontend', default='mnemox-frontend-1')
    args = parser.parse_args()
    report = verify(Path(__file__).resolve().parents[1], args.expected_revision, args.backend, args.frontend,
                    expected_backend_revision=args.expected_backend_revision)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (subprocess.SubprocessError, OSError, KeyError, TypeError, ValueError) as error:
        # Never echo a failing command or its unfiltered output.
        print(json.dumps({'ok': False, 'error_type': type(error).__name__}))
        sys.exit(2)
