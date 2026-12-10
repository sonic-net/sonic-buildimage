#!/usr/bin/env python3
"""Check P4RT cache inputs without building packages or running Bazel."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
P4RT = 'sonic-p4rt_0.0.1_amd64.deb'
SWSS_COMMON = 'libswsscommon_1.0.0_amd64.deb'
SWSS_COMMON_DEV = 'libswsscommon-dev_1.0.0_amd64.deb'

# The real P4RT rules in the order a build reads them, then a stand-in for
# libswsscommon (rules/swss-common.mk and .dep): a cached submodule package
# with derived development and debug packages.
RULES = f'''.SECONDEXPANSION:
SRC_PATH = src
RULES_PATH = rules
TARGET_PATH = target
DEBS_PATH = target/debs/trixie
DOCKERS_PATH = dockers
CONFIGURED_PLATFORM = undefined
CONFIGURED_ARCH = amd64
SONIC_DPKG_CACHE_METHOD = none
SONIC_BUILD_QUIETER = 1
include rules/functions
include rules/docker-p4rt.mk
include rules/p4rt.mk
LIBSWSSCOMMON = {SWSS_COMMON}
$(LIBSWSSCOMMON)_SMDEP_FILES = src/sonic-swss-common/common/schema.h
SONIC_DPKG_DEBS = $(LIBSWSSCOMMON)
LIBSWSSCOMMON_DEV = {SWSS_COMMON_DEV}
$(eval $(call add_derived_package,$(LIBSWSSCOMMON),$(LIBSWSSCOMMON_DEV)))
LIBSWSSCOMMON_DBG = libswsscommon-dbgsym_1.0.0_amd64.deb
$(eval $(call add_derived_package,$(LIBSWSSCOMMON),$(LIBSWSSCOMMON_DBG)))
'''


class P4rtCacheTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name in ('Makefile.cache', 'rules/functions', 'rules/p4rt.mk', 'rules/p4rt.dep',
                     'rules/docker-p4rt.mk',
                     'scripts/prepare_docker_buildinfo.sh', 'scripts/build_mirror_config.sh',
                     'scripts/versions_manager.py', 'scripts/python_lock_pins.py',
                     'tools/bazel/private_server.sh'):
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

    def make(self, makefile, goal, *variables):
        command = ['make', '--no-print-directory', '-s', '-f', '-',
                   'SONIC_COMMON_BASE_FILES_LIST=',
                   'SONIC_DPKG_CACHE_DIR=' + str(self.root), *variables, goal]
        result = subprocess.run(command, input=RULES + makefile, text=True, cwd=self.root,
                                env=dict(os.environ, PWD=str(self.root)),
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.splitlines()

    def cache_keys(self, *variables, swss_common='cached'):
        """Return the cache file name of sonic-p4rt and the dependency hash of its image.

        The name is <DEP_MOD_SHA>-<MOD_HASH>. libswsscommon is cached, and the
        content of its hash files is swss_common.
        """
        debs = self.root / 'target/debs/trixie'
        debs.mkdir(parents=True, exist_ok=True)
        for suffix in ('.flags', '.dep.sha', '.smdep.smsha'):
            (debs / (SWSS_COMMON + suffix)).write_text(swss_common + '\n')
        package, image = self.make('''include Makefile.cache
keys: $(DEBS_PATH)/$(SONIC_P4RT).dep
\t$(call GET_MOD_DEP_SHA,$(SONIC_P4RT))
\t$(call GET_MOD_SHA,$(SONIC_P4RT))
\t$(call GET_MOD_DEP_SHA,$(DOCKER_P4RT))
\t@echo $($(SONIC_P4RT)_DEP_MOD_SHA)-$($(SONIC_P4RT)_MOD_HASH)
\t@echo $($(DOCKER_P4RT)_DEP_MOD_SHA)
''', 'keys', *variables)
        self.assertRegex(package, '^[0-9a-f]+-[0-9a-f]+$')
        self.assertRegex(image, '^[0-9a-f]+$')
        return package, image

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

    def test_package_cache_name_ignores_native_swss_common(self):
        # The lists keep libswsscommon: the build order, the images and the SBOM read them.
        depends, rdepends = self.make('''print:
\t@echo '$($(SONIC_P4RT)_DEPENDS)'
\t@echo '$($(SONIC_P4RT)_RDEPENDS)'
''', 'print')
        self.assertEqual((depends.split(), rdepends.split()), ([SWSS_COMMON_DEV], [SWSS_COMMON]))
        name, _ = self.cache_keys()
        with self.subTest('libswsscommon inputs changed'):
            self.assertEqual(self.cache_keys(swss_common='changed')[0], name)
        # A dependency's hashes are make variables only in the make process
        # that ran its recipe.
        with self.subTest('libswsscommon recipe ran in this make process'):
            self.assertEqual(self.cache_keys(SWSS_COMMON + '_DEP_MOD_SHA=0123',
                                             SWSS_COMMON + '_MOD_HASH=4567')[0], name)
        with self.subTest('setting names the derived development package'):
            self.assertEqual(self.cache_keys(P4RT + '_CACHE_KEY_IGNORE_DEPS=' + SWSS_COMMON_DEV,
                                             swss_common='changed')[0], name)

    def test_only_the_p4rt_package_ignores_native_swss_common(self):
        with self.subTest('package without the setting'):
            cleared = P4RT + '_CACHE_KEY_IGNORE_DEPS='
            self.assertNotEqual(self.cache_keys(cleared, swss_common='changed')[0],
                                self.cache_keys(cleared)[0])
        with self.subTest('image'):
            self.assertNotEqual(self.cache_keys(swss_common='changed')[1], self.cache_keys()[1])

    def test_local_change_to_native_swss_common_still_marks_the_package_modified(self):
        # A dependency that this make run found locally modified sends the save to the local cache.
        (self.root / 'target/debs/trixie').mkdir(parents=True)
        check = '''include Makefile.cache
check: $(DEBS_PATH)/$(SONIC_P4RT).dep
\t$(call GET_MOD_DEP_SHA,$(SONIC_P4RT))
\t$(call GET_MODIFIED_FILES,$(SONIC_P4RT))
\t@echo $(if $(filter $(LIBSWSSCOMMON),$($(SONIC_P4RT)_FILES_MODIFIED)),modified,unmodified)
'''
        self.assertEqual(self.make(check, 'check'), ['unmodified'])
        self.assertEqual(self.make(check, 'check', SWSS_COMMON + '_FILES_MODIFIED=M common/schema.h'),
                         ['modified'])

    def test_package_cache_name_follows_p4rt_inputs(self):
        name, _ = self.cache_keys()
        with self.subTest('flags'):
            self.assertNotEqual(self.cache_keys('SLAVE_BASE_TAG=other')[0], name)
        for path in ('src/sonic-p4rt/Makefile', 'src/sonic-p4rt/sonic-pins/runtime.cc',
                     'rules/p4rt.mk', 'rules/p4rt.dep'):
            with self.subTest(path):
                with (self.root / path).open('a') as file:
                    file.write('# Changed\n')
                changed, _ = self.cache_keys()
                self.assertNotEqual(changed, name)
                name = changed

    def test_recipe_tripwire_for_native_swss_common(self):
        """Trip on the known ways to build against a native swss-common.

        This does not prove that the recipe is independent of native packages.
        """
        native = '/sonic/src/sonic-swss-common'
        known_ways = ('--override_repository', '--override_module', '/usr/include/swss', native)

        def native_inputs(recipe):
            return [way for way in known_ways if way in recipe]

        # Recipe lines that build against the native checkout, and a Bzlmod override.
        for recipe, ways in (
                ('BAZEL_BUILD_OPTS += --override_repository=sonic_swss_common=' + native,
                 ['--override_repository', native]),
                ('cp /usr/include/swss/cfg_schema.h ' + native + '/common/cfg_schema.h',
                 ['/usr/include/swss', native]),
                ('BAZEL_BUILD_OPTS += --override_module=sonic-swss-common=' + native,
                 ['--override_module', native])):
            self.assertEqual(native_inputs(recipe), ways)
        self.assertEqual(native_inputs((ROOT / 'src/sonic-p4rt/Makefile').read_text()), [],
                         'src/sonic-p4rt/Makefile reads a native input: keep its package out of '
                         '$(SONIC_P4RT)_CACHE_KEY_IGNORE_DEPS in rules/p4rt.dep so that it is '
                         'part of the cache key')


if __name__ == '__main__':
    unittest.main()
