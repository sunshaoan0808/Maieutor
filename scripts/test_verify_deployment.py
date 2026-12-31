#!/usr/bin/env python3
"""Focused deployment checks; no Docker daemon or application database required."""
from __future__ import annotations
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('deployment_verifier', ROOT / 'scripts/verify_deployment.py')
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)
SHA = 'a' * 40
OTHER_SHA = 'b' * 40


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        output = ROOT / 'output/core-20261007'
        output.mkdir(parents=True, exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(prefix='deployment-test-', dir=output)
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        contents = {
            'backend/app/main.py': 'app source',
            'backend/alembic/env.py': 'migration source',
            'backend/requirements.txt': 'dependencies',
            'backend/run_migrations.py': 'migration runner',
            'frontend/src/main.ts': 'frontend source',
            'frontend/public/favicon.svg': '<svg />',
            'frontend/scripts/build.mjs': 'build script',
            'frontend/index.html': '<html></html>',
            'frontend/nginx.conf': 'nginx config',
            'frontend/Dockerfile': 'image source',
            'frontend/.dockerignore': 'node_modules',
            'frontend/package.json': '{}',
            'frontend/package-lock.json': '{}',
            'frontend/tsconfig.json': '{}',
            'frontend/vite.config.ts': 'vite config',
        }
        for name, value in contents.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value)
        self.backend = {name.removeprefix('backend/'): digest(value)
                        for name, value in contents.items() if name.startswith('backend/')}
        self.sources = {name.removeprefix('frontend/'): digest(value)
                        for name, value in contents.items() if name.startswith('frontend/')}
        self.assets = {'index.html': digest('compiled html'), 'assets/main.js': digest('compiled script')}
        self.manifest = {'schema_version': 1, 'revision': SHA, 'sources': dict(self.sources), 'assets': dict(self.assets)}
        self.nginx_hash = self.sources['nginx.conf']
        self.head = SHA
        self.backend_revision = SHA
        self.dirty = ''
        self.docker_calls = []

    def run_command(self, args, *, cwd):
        self.assertEqual(cwd, self.root)
        if args[:3] == ['git', 'rev-parse', 'HEAD']:
            return self.head
        if args[:2] == ['git', 'status']:
            return self.dirty
        if args[:2] == ['git', 'ls-files']:
            hashes, prefix = (self.sources, 'frontend/') if args[-1] == 'frontend' else (self.backend, 'backend/')
            return '\0'.join(prefix + name for name in hashes) + '\0'
        self.docker_calls.append(args)
        if args[:2] == ['docker', 'inspect']:
            self.assertIn('--format', args)
            self.assertNotIn('.Config.Env', args[3])
            return json.dumps({'revision': self.backend_revision if args[-1] == 'backend' else SHA,
                               'running': True, 'image_id': 'sha256:test'})
        if args[:4] == ['docker', 'exec', 'backend', 'python']:
            return json.dumps(self.backend)
        if args[:4] == ['docker', 'exec', 'frontend', 'head']:
            return json.dumps(self.manifest)
        if args[:4] == ['docker', 'exec', 'frontend', 'sh']:
            return '\n'.join(f'{value}  ./{name}' for name, value in self.assets.items())
        if args[:4] == ['docker', 'exec', 'frontend', 'sha256sum']:
            return self.nginx_hash + '  /etc/nginx/conf.d/default.conf'
        raise AssertionError(args)

    def verify(self, expected=SHA, *, backend_revision=None):
        with patch.object(verifier, 'command', side_effect=self.run_command):
            return verifier.verify(self.root, expected, 'backend', 'frontend',
                                   expected_backend_revision=backend_revision)

    def test_clean_checkout_and_exact_container_artifacts_pass(self):
        self.assertTrue(self.verify()['ok'])

    def test_frontend_only_release_requires_explicit_retained_backend_revision(self):
        self.backend_revision = OTHER_SHA
        self.assertFalse(self.verify()['ok'])
        result = self.verify(backend_revision=OTHER_SHA)
        self.assertTrue(result['ok'])
        self.assertEqual(result['expected_backend_revision'], OTHER_SHA)

    def test_retained_backend_revision_does_not_bypass_source_hashes(self):
        self.backend_revision = OTHER_SHA
        (self.root / 'backend/app/main.py').write_text('unreleased backend source')
        result = self.verify(backend_revision=OTHER_SHA)
        self.assertFalse(result['ok'])
        self.assertEqual(result['backend_sources']['mismatches'], ['app/main.py'])

    def test_retained_backend_revision_must_be_a_full_sha(self):
        with self.assertRaises(ValueError):
            self.verify(backend_revision='unverified')
        self.assertEqual(self.docker_calls, [])

    def test_explicit_expected_revision_must_match_head_before_docker(self):
        result = self.verify(OTHER_SHA)
        self.assertFalse(result['ok'])
        self.assertFalse(result['checkout_matches'])
        self.assertEqual(self.docker_calls, [])

    def test_dirty_production_checkout_stops_before_docker(self):
        self.dirty = ' M frontend/src/main.ts'
        self.assertFalse(self.verify()['ok'])
        self.assertEqual(self.docker_calls, [])

    def test_modified_source_or_manifest_revision_fails(self):
        for field in ['source', 'revision']:
            with self.subTest(field=field):
                self.manifest['sources'] = dict(self.sources)
                self.manifest['revision'] = SHA
                if field == 'source':
                    self.manifest['sources']['src/main.ts'] = digest('older source')
                else:
                    self.manifest['revision'] = OTHER_SHA
                self.assertFalse(self.verify()['ok'])

    def test_asset_tampering_missing_and_extra_are_distinguished(self):
        self.assets['index.html'] = digest('wrong served html')
        del self.assets['assets/main.js']
        self.assets['assets/stale.js'] = digest('stale script')
        result = self.verify()
        self.assertFalse(result['ok'])
        self.assertEqual(result['frontend_assets']['mismatches'], ['index.html'])
        self.assertEqual(result['frontend_assets']['missing'], ['assets/main.js'])
        self.assertEqual(result['frontend_assets']['extra'], ['assets/stale.js'])

    def test_modified_runtime_nginx_configuration_fails(self):
        self.nginx_hash = digest('different proxy or web root')
        result = self.verify()
        self.assertFalse(result['ok'])
        self.assertFalse(result['frontend_nginx_config_matches'])

    def test_missing_extra_and_modified_backend_files_fail(self):
        actual = dict(self.backend)
        actual['app/main.py'] = digest('different backend source')
        del actual['alembic/env.py']
        actual['app/stale.py'] = digest('stale backend source')
        original_command = self.run_command
        def changed_backend(args, *, cwd):
            if args[:4] == ['docker', 'exec', 'backend', 'python']:
                return json.dumps(actual)
            return original_command(args, cwd=cwd)
        with patch.object(verifier, 'command', side_effect=changed_backend):
            result = verifier.verify(self.root, SHA, 'backend', 'frontend')
        self.assertFalse(result['ok'])
        self.assertEqual(result['backend_sources']['missing'], ['alembic/env.py'])
        self.assertEqual(result['backend_sources']['extra'], ['app/stale.py'])
        self.assertEqual(result['backend_sources']['mismatches'], ['app/main.py'])

    def test_manifest_rejects_path_traversal_absolute_paths_and_duplicate_keys(self):
        for name in ['.', '../private', '/etc/passwd', 'assets/../../private', 'assets//main.js',
                     'assets/./main.js', 'assets\\main.js', 'assets/line\nbreak']:
            with self.subTest(name=name):
                self.manifest['assets'] = {'index.html': digest('html'), name: digest('data')}
                with self.assertRaises(ValueError):
                    verifier.parse_manifest(json.dumps(self.manifest))
        with self.assertRaises(ValueError):
            verifier.parse_manifest('{"schema_version":1,"schema_version":1}')
        with self.assertRaises(ValueError):
            verifier.parse_asset_hashes(digest('data') + '  ./../private')

    def test_real_manifest_writer_matches_source_and_dist_and_stays_private(self):
        frontend = self.root / 'frontend'
        (frontend / 'dist/assets').mkdir(parents=True)
        (frontend / 'dist/index.html').write_text('compiled html')
        (frontend / 'dist/assets/main.js').write_text('compiled script')
        output = self.root / 'private-manifest.json'
        script = ('import { writeManifest } from ' +
                  json.dumps((ROOT / 'frontend/scripts/write-build-manifest.mjs').as_uri()) +
                  '; await writeManifest(JSON.parse(process.argv[1]));')
        config = {'root': str(frontend), 'output': str(output), 'revision': SHA}
        subprocess.run(['node', '--input-type=module', '-e', script, json.dumps(config)],
                       cwd=ROOT, check=True, capture_output=True, timeout=10)
        manifest = verifier.parse_manifest(output.read_text())
        self.assertEqual(manifest['sources'], self.sources)
        self.assertEqual(manifest['assets'], self.assets)
        self.assertFalse((frontend / 'dist/private-manifest.json').exists())

        config['output'] = str(frontend / 'dist/exposed-manifest.json')
        failed = subprocess.run(['node', '--input-type=module', '-e', script, json.dumps(config)],
                                cwd=ROOT, capture_output=True, timeout=10)
        self.assertNotEqual(failed.returncode, 0)
        self.assertFalse((frontend / 'dist/exposed-manifest.json').exists())

    def test_manifest_writer_rejects_symlink_source(self):
        frontend = self.root / 'frontend'
        (frontend / 'src/linked.ts').symlink_to(frontend / 'src/main.ts')
        script = ('import { writeManifest } from ' +
                  json.dumps((ROOT / 'frontend/scripts/write-build-manifest.mjs').as_uri()) +
                  '; await writeManifest(JSON.parse(process.argv[1]));')
        config = {'root': str(frontend), 'output': str(self.root / 'private.json'), 'revision': SHA}
        result = subprocess.run(['node', '--input-type=module', '-e', script, json.dumps(config)],
                                cwd=ROOT, capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / 'private.json').exists())


if __name__ == '__main__':
    unittest.main()
