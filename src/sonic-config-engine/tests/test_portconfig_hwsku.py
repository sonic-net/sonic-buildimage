import json
import os
import shutil
import sys
import tempfile
from unittest import TestCase

from portconfig import get_breakout_mode, get_hwsku_file_name

if sys.version_info.major == 3:
    from unittest import mock
else:
    import mock


class TestHwskuFileDiscovery(TestCase):
    def setUp(self):
        self.asic_paths = [
            '/usr/share/sonic/device/test-platform/test-hwsku/0/hwsku.json',
            '/usr/share/sonic/platform/test-hwsku/0/hwsku.json',
            '/usr/share/sonic/test-hwsku/0/hwsku.json',
        ]
        self.shared_paths = [
            '/usr/share/sonic/hwsku/hwsku.json',
            '/usr/share/sonic/device/test-platform/test-hwsku/hwsku.json',
            '/usr/share/sonic/platform/test-hwsku/hwsku.json',
            '/usr/share/sonic/test-hwsku/hwsku.json',
        ]

    def test_all_asic_paths_take_precedence_over_shared_files(self):
        for index, expected in enumerate(self.asic_paths):
            available = set(self.asic_paths[index:] + self.shared_paths)
            with mock.patch('portconfig.os.path.isfile', side_effect=available.__contains__):
                self.assertEqual(get_hwsku_file_name('test-hwsku', 'test-platform', '0'), expected)

    def test_shared_fallback_order_with_and_without_asic(self):
        for asic in (None, '0'):
            for index, expected in enumerate(self.shared_paths):
                available = set(self.shared_paths[index:])
                with mock.patch('portconfig.os.path.isfile', side_effect=available.__contains__):
                    self.assertEqual(get_hwsku_file_name('test-hwsku', 'test-platform', asic), expected)

    def test_asic_paths_without_platform(self):
        for index, expected in enumerate(self.asic_paths[1:], start=1):
            available = set(self.asic_paths[index:] + self.shared_paths)
            with mock.patch('portconfig.os.path.isfile', side_effect=available.__contains__):
                self.assertEqual(get_hwsku_file_name(hwsku='test-hwsku', asic='0'), expected)

    @mock.patch('portconfig.device_info.get_platform')
    @mock.patch('portconfig.device_info.get_hwsku')
    def test_missing_values_are_not_inferred(self, get_hwsku, get_platform):
        available = set(self.asic_paths + self.shared_paths)
        with mock.patch('portconfig.os.path.isfile', side_effect=available.__contains__):
            self.assertEqual(get_hwsku_file_name(asic='0'), self.shared_paths[0])
            self.assertEqual(get_hwsku_file_name(platform='test-platform', asic='0'), self.shared_paths[0])
            self.assertEqual(get_hwsku_file_name(hwsku='test-hwsku', asic='0'), self.asic_paths[1])
        get_hwsku.assert_not_called()
        get_platform.assert_not_called()

    @mock.patch('portconfig.os.path.isfile', return_value=False)
    def test_no_matching_file(self, isfile):
        self.assertIsNone(get_hwsku_file_name('test-hwsku', 'test-platform', '0'))


class TestBreakoutHwskuConfig(TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.directory)
        self.explicit = os.path.join(self.directory, 'custom-hwsku.json')
        self.installed = os.path.join(self.directory, 'installed-hwsku.json')
        for path, mode in ((self.explicit, '4x25G'), (self.installed, '1x100G')):
            with open(path, 'w') as stream:
                json.dump({'interfaces': {'Ethernet0': {'default_brkout_mode': mode}}}, stream)

    @mock.patch('portconfig.get_hwsku_file_name')
    def test_explicit_hwsku_config_overrides_discovery(self, find_hwsku):
        find_hwsku.return_value = self.installed
        for asic in (None, '0'):
            table = get_breakout_mode('test-hwsku', 'test-platform', 'platform.json', asic,
                                     hwsku_config_file=self.explicit)
            self.assertEqual(table, {'Ethernet0': {'brkout_mode': '4x25G'}})
        find_hwsku.assert_not_called()

    @mock.patch('portconfig.get_hwsku_file_name')
    def test_without_override_uses_automatic_asic_lookup(self, find_hwsku):
        find_hwsku.return_value = self.installed
        table = get_breakout_mode('test-hwsku', 'test-platform', 'platform.json', '0')
        self.assertEqual(table, {'Ethernet0': {'brkout_mode': '1x100G'}})
        find_hwsku.assert_called_once_with('test-hwsku', 'test-platform', '0', include_platform_root=False)

    @mock.patch('portconfig.get_hwsku_file_name')
    def test_invalid_explicit_file_does_not_fall_back(self, find_hwsku):
        find_hwsku.return_value = self.installed
        with open(self.explicit, 'w') as stream:
            json.dump({}, stream)
        with self.assertRaises(Exception) as raised:
            get_breakout_mode('test-hwsku', 'test-platform', 'platform.json', '0',
                              hwsku_config_file=self.explicit)
        self.assertEqual(str(raised.exception), 'hwsku_dict is empty')
        find_hwsku.assert_not_called()

    @mock.patch('portconfig.get_hwsku_file_name')
    def test_ini_port_config_does_not_generate_breakout_table(self, find_hwsku):
        self.assertIsNone(get_breakout_mode('test-hwsku', 'test-platform', 'port_config.ini', '0',
                                           hwsku_config_file=self.explicit))
        find_hwsku.assert_not_called()
