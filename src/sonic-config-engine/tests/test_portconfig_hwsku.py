import sys
from unittest import TestCase

from portconfig import get_hwsku_file_name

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
