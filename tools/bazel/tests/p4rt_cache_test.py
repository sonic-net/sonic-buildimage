#!/usr/bin/env python3
"""Check P4RT cache inputs without building packages or running Bazel."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]


class P4rtCacheTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name in ('Makefile.cache', 'rules/functions', 'rules/p4rt.mk', 'rules/p4rt.dep',
                     'scripts/prepare_docker_buildinfo.sh', 'scripts/build_mirror_config.sh',
                     'scripts/versions_manager.py', 'tools/bazel/private_server.sh'):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        (self.root / '.platform').write_text('fixture\n')
        (self.root / 'Makefile').write_text('# Unrelated root Makefile\n')
        source = self.root / 'src/sonic-p4rt'
        source.mkdir(parents=True)
        (source / 'Makefile').write_text('# P4RT source Makefile\n')
        self.readme = source / 'README.bazel.md'
        self.readme.write_text('P4RT source instructions\n')
        self.mirrors = source / 'source_mirrors.cfg'
        self.mirrors.write_text('# P4RT source mirrors\n')
        pins = source / 'sonic-pins'
        pins.mkdir()
        (pins / 'runtime.cc').write_text('// P4RT source\n')
        for directory, files in ((self.root, ['tools/bazel/private_server.sh',
                                            'src/sonic-p4rt/Makefile',
                                            'src/sonic-p4rt/README.bazel.md',
                                            'src/sonic-p4rt/source_mirrors.cfg']),
                                 (pins, ['runtime.cc'])):
            subprocess.run(['git', 'init', '--quiet'], cwd=directory, check=True)
            subprocess.run(['git', 'add', '--', *files], cwd=directory, check=True)

    def cache_inputs(self, extension, category):
        name = 'sonic-p4rt_0.0.1_amd64.' + extension
        directory = 'target/' + category + '/trixie'
        (self.root / directory).mkdir(parents=True, exist_ok=True)
        makefile = f'''.SECONDEXPANSION:
SRC_PATH = src
RULES_PATH = rules
TARGET_PATH = target
DEBS_PATH = {directory}
FILES_PATH = {directory}
CONFIGURED_PLATFORM = undefined
SONIC_DPKG_CACHE_METHOD = none
SONIC_BUILD_QUIETER = 1
SONIC_COMMON_BASE_FILES_LIST =
SONIC_P4RT = {name}
$(SONIC_P4RT)_SRC_PATH = src/sonic-p4rt
SONIC_MAKE_{'DEBS' if category == 'debs' else 'FILES'} = $(SONIC_P4RT)
include Makefile.cache
'''
        command = ['make', '--no-print-directory', '-s', '-f', '-',
                   'SONIC_COMMON_BASE_FILES_LIST=',
                   'SONIC_DPKG_CACHE_DIR=' + str(self.root),
                   directory + '/' + name + '.dep']
        result = subprocess.run(command, input=makefile, text=True, cwd=self.root,
                                env=dict(os.environ, PWD=str(self.root)),
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        sidecar = self.root / directory / (name + '.dep')
        files = sidecar.read_text().split()
        self.assertIn('src/sonic-p4rt/README.bazel.md', files)
        self.assertIn('src/sonic-p4rt/Makefile', files)
        self.assertIn('tools/bazel/private_server.sh', files)
        self.assertIn('src/sonic-p4rt/source_mirrors.cfg', files)
        self.assertNotIn('tools/bazel/p4rt_common_sdk.py', files)
        self.assertNotIn('README.bazel.md', files)
        self.assertNotIn('Makefile', files)
        self.assertNotIn('src/sonic-p4rt/sonic-pins', files)
        self.assertEqual(sidecar.with_suffix('.smdep').read_text().split(),
                         ['sonic-pins/runtime.cc'])
        return sidecar.with_suffix('.dep.sha').read_text()

    def cache_access(self, *variables):
        makefile = '''.SECONDEXPANSION:
SRC_PATH = src
RULES_PATH = rules
TARGET_PATH = target
DEBS_PATH = target/debs/trixie
CONFIGURED_PLATFORM = undefined
SONIC_BUILD_QUIETER = 1
SONIC_P4RT = sonic-p4rt_0.0.1_amd64.deb
$(SONIC_P4RT)_SRC_PATH = src/sonic-p4rt
SONIC_MAKE_DEBS = $(SONIC_P4RT)
include Makefile.cache
access:
\t@echo read=$(call CHECK_RCACHE_ENABLED,$(SONIC_P4RT))
\t@echo write=$(call CHECK_WCACHE_ENABLED,$(SONIC_P4RT))
'''
        command = ['make', '--no-print-directory', '-s', '-f', '-',
                   'SONIC_COMMON_BASE_FILES_LIST=', 'SLAVE_BASE_TAG=fixture',
                   'SONIC_DPKG_CACHE_DIR=' + str(self.root), *variables, 'access']
        result = subprocess.run(command, input=makefile, text=True, cwd=self.root,
                                env=dict(os.environ, PWD=str(self.root)),
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return dict(field.split('=', 1) for field in result.stdout.split())

    def test_method_override_lets_write_only_builds_restore_the_package(self):
        for override, read, write in ((None, '', 'enabled'),
                                      ('rcache', 'enabled', ''),
                                      ('rwcache', 'enabled', 'enabled')):
            with self.subTest(override=override):
                variables = ['SONIC_DPKG_CACHE_METHOD=wcache']
                if override:
                    variables.append('SONIC_DPKG_CACHE_METHOD_OVERRIDE=' + override)
                self.assertEqual(self.cache_access(*variables),
                                 {'read': read, 'write': write})

    def test_deb_cache_tracks_the_source_directory(self):
        before = self.cache_inputs('deb', 'debs')
        self.readme.write_text('Updated P4RT source instructions\n')
        updated = self.cache_inputs('deb', 'debs')
        self.assertNotEqual(before, updated)
        self.mirrors.write_text('# Updated P4RT source mirrors\n')
        self.assertNotEqual(updated, self.cache_inputs('deb', 'debs'))

    def test_tar_cache_tracks_the_source_directory(self):
        self.cache_inputs('tar.bz2', 'files')

    def test_private_server_helper_changes_invalidate_both_cache_formats(self):
        helper = self.root / 'tools/bazel/private_server.sh'
        for extension, category in (('deb', 'debs'), ('tar.bz2', 'files')):
            with self.subTest(extension=extension):
                before = self.cache_inputs(extension, category)
                helper.write_text(helper.read_text() + '\n# Changed Bazel helper\n')
                self.assertNotEqual(before, self.cache_inputs(extension, category))


if __name__ == '__main__':
    unittest.main()
