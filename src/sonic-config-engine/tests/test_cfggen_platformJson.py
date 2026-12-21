import ast
import json
import os
import shutil
import subprocess
import tempfile
import sys
import ast
import tests.common_utils as utils

from unittest import TestCase
from portconfig import get_port_config, INTF_KEY

if sys.version_info.major == 3:
    from unittest import mock
else:
    import mock

# Global Variable
PLATFORM_OUTPUT_FILE = "platform_output.json"


class TestCfgGenPlatformJson(TestCase):

    def setUp(self):
        self.test_dir = os.path.dirname(os.path.realpath(__file__))
        self.script_file = utils.cfggen_command(os.path.join(self.test_dir, '..', 'sonic-cfggen'))
        self.platform_sample_graph = os.path.join(self.test_dir, 'platform-sample-graph.xml')
        self.platform_json = os.path.join(self.test_dir, 'sample_platform.json')
        self.hwsku_json = os.path.join(self.test_dir, 'sample_hwsku.json')

    def run_script(self, argument, check_stderr=False):
        print('\n    Running sonic-cfggen ', argument)
        if check_stderr:
            output = subprocess.check_output(self.script_file + argument, stderr=subprocess.STDOUT)
        else:
            output = subprocess.check_output(self.script_file + argument)

        if utils.PY3x:
            output = output.decode()

        linecount = output.strip().count('\n')
        if linecount <= 0:
            print('    Output: ' + output.strip())
        else:
            print('    Output: ({0} lines, {1} bytes)'.format(linecount + 1, len(output)))
        return output

    @mock.patch.dict(os.environ, {'CFGGEN_UNIT_TESTING': '2'})
    def test_hwsku_override_keeps_port_and_breakout_layout_consistent(self):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory)
        platform = os.path.join(directory, 'platform.json')
        hwsku = os.path.join(directory, 'custom-hwsku.json')
        with open(platform, 'w') as stream:
            json.dump({'interfaces': {'Ethernet0': {
                'index': '1,1,1,1',
                'lanes': '0,1,2,3',
                'breakout_modes': {
                    '1x100G': ['Eth1'],
                    '4x25G': ['Eth1/1', 'Eth1/2', 'Eth1/3', 'Eth1/4'],
                },
            }}}, stream)
        with open(hwsku, 'w') as stream:
            json.dump({'interfaces': {
                'Ethernet0': {'default_brkout_mode': '4x25G'},
            }}, stream)
        for namespace_args in ([], ['-n', 'asic0']):
            output = self.run_script(
                ['-k', 'test-hwsku', '-p', platform, '-S', hwsku, '--print-data'] + namespace_args)
            data = json.loads(output)
            self.assertEqual(set(data['PORT']), {'Ethernet0', 'Ethernet1', 'Ethernet2', 'Ethernet3'})
            self.assertTrue(all(port['speed'] == '25000' for port in data['PORT'].values()))
            self.assertEqual(data['BREAKOUT_CFG'], {'Ethernet0': {'brkout_mode': '4x25G'}})

    def test_automatic_asic_hwsku_and_ini_fallback(self):
        from io import StringIO
        from runpy import run_path

        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory)
        platform, hwsku = 'test-platform', 'test-hwsku'
        platform_dir = os.path.join(directory, platform)
        cases = (
            ('0', '2x50G', 'on', {'Ethernet0', 'Ethernet2'}),
            ('1', '1x100G[40G]', 'off', {'Ethernet0'}),
            ('2', None, None, {'Ethernet20'}),
        )
        for asic, mode, training, _ in cases:
            asic_dir = os.path.join(platform_dir, hwsku, asic)
            os.makedirs(asic_dir)
            with open(os.path.join(asic_dir, 'port_config.ini'), 'w') as stream:
                stream.write('Ethernet20 4,5,6,7 Eth20 2\n')
            if mode:
                with open(os.path.join(asic_dir, 'hwsku.json'), 'w') as stream:
                    json.dump({'interfaces': {'Ethernet0': {
                        'default_brkout_mode': mode, 'link_training': training,
                    }}}, stream)
        shutil.copyfile(self.platform_json, os.path.join(platform_dir, 'platform.json'))

        # A shared default must not override either ASIC's local JSON.
        shared_hwsku_dir = os.path.join(directory, 'hwsku')
        os.makedirs(shared_hwsku_dir)
        with open(os.path.join(shared_hwsku_dir, 'hwsku.json'), 'w') as stream:
            json.dump({'interfaces': {'Ethernet0': {
                'default_brkout_mode': '4x25G[10G]', 'link_training': 'off',
            }}}, stream)

        script = os.path.join(self.test_dir, '..', 'sonic-cfggen')
        container_platform = os.path.join(directory, 'platform')
        main = run_path(script)['main']
        with mock.patch.multiple(
            'sonic_py_common.device_info', HOST_DEVICE_PATH=directory,
            CONTAINER_PLATFORM_PATH=container_platform, USR_SHARE_SONIC_PATH=directory,
            get_platform=mock.Mock(return_value=platform),
            get_localhost_info=mock.Mock(return_value=None),
        ), mock.patch.multiple(
            'portconfig', PLATFORM_ROOT_PATH=directory, SONIC_ROOT_PATH=directory,
            PLATFORM_ROOT_PATH_DOCKER=container_platform,
            HWSKU_ROOT_PATH=shared_hwsku_dir,
            db_connect_configdb=mock.Mock(return_value=None),
        ), mock.patch.dict(main.__globals__, load_namespace_config=lambda: None):
            for asic, mode, training, expected_ports in cases:
                args = [script, '-k', hwsku, '-n', 'asic' + asic, '--print-data']
                with mock.patch.object(sys, 'argv', args), \
                        mock.patch.object(sys, 'stdout', StringIO()) as output:
                    main()
                data = json.loads(output.getvalue())
                self.assertEqual(set(data['PORT']), expected_ports)
                if mode:
                    for port in data['PORT'].values():
                        self.assertEqual(port['link_training'], training)
                    self.assertEqual(data['BREAKOUT_CFG'], {'Ethernet0': {'brkout_mode': mode}})
                else:
                    self.assertEqual(data['PORT']['Ethernet20']['lanes'], '4,5,6,7')
                    self.assertNotIn('BREAKOUT_CFG', data)

    def test_dummy_run(self):
        argument = []
        output = self.run_script(argument)
        self.assertEqual(output, '')

    def test_print_data(self):
        argument = ['-m', self.platform_sample_graph, '-p', self.platform_json, '-S', self.hwsku_json, '--print-data']
        output = self.run_script(argument)
        self.assertTrue(len(output.strip()) > 0)

    # Check whether all interfaces present or not as per platform.json
    def test_platform_json_interfaces_keys(self):
        argument = ['-m', self.platform_sample_graph, '-p', self.platform_json, '-S', self.hwsku_json, '-v', "PORT.keys()|list"]
        output = self.run_script(argument)
        self.maxDiff = None

        expected = [
            'Ethernet0', 'Ethernet4', 'Ethernet6', 'Ethernet8', 'Ethernet9', 'Ethernet10', 'Ethernet11', 'Ethernet12', 'Ethernet13', 'Ethernet14', 'Ethernet16',
            'Ethernet18', 'Ethernet19', 'Ethernet20', 'Ethernet24', 'Ethernet26', 'Ethernet28', 'Ethernet29', 'Ethernet30', 'Ethernet31', 'Ethernet32', 'Ethernet33',
            'Ethernet34', 'Ethernet36', 'Ethernet38', 'Ethernet39', 'Ethernet40', 'Ethernet44', 'Ethernet46', 'Ethernet48', 'Ethernet49', 'Ethernet50', 'Ethernet51',
            'Ethernet52', 'Ethernet53', 'Ethernet54', 'Ethernet56', 'Ethernet58', 'Ethernet59', 'Ethernet60', 'Ethernet64', 'Ethernet66', 'Ethernet68', 'Ethernet69',
            'Ethernet70', 'Ethernet71', 'Ethernet72', 'Ethernet73', 'Ethernet74', 'Ethernet76', 'Ethernet78', 'Ethernet79', 'Ethernet80', 'Ethernet84', 'Ethernet86',
            'Ethernet88', 'Ethernet89', 'Ethernet90', 'Ethernet91', 'Ethernet92', 'Ethernet93', 'Ethernet94', 'Ethernet96', 'Ethernet98', 'Ethernet99', 'Ethernet100',
            'Ethernet104', 'Ethernet106', 'Ethernet108', 'Ethernet109', 'Ethernet110', 'Ethernet111', 'Ethernet112', 'Ethernet113', 'Ethernet114', 'Ethernet116',
            'Ethernet118', 'Ethernet119', 'Ethernet120', 'Ethernet124', 'Ethernet126', 'Ethernet128', 'Ethernet132', 'Ethernet136', 'Ethernet137', 'Ethernet138',
            'Ethernet139', 'Ethernet140', 'Ethernet141', 'Ethernet142', 'Ethernet144'
            ]

        self.assertEqual(sorted(ast.literal_eval(output.strip())), sorted(expected))

    # Check specific Interface with it's proper configuration as per platform.json
    def test_platform_json_specific_ethernet_interfaces(self):

        argument = ['-m', self.platform_sample_graph, '-p', self.platform_json, '-S', self.hwsku_json, '-v', "PORT[\'Ethernet8\']"]
        output = self.run_script(argument)
        self.maxDiff = None
        expected = "{'index': '3', 'lanes': '8', 'description': 'Eth3/1', 'mtu': '9100', 'alias': 'Eth3/1', 'pfc_asym': 'off', 'speed': '25000', 'subport': '1', 'tpid': '0x8100'}"
        self.assertEqual(utils.to_dict(output.strip()), utils.to_dict(expected))

        argument = ['-m', self.platform_sample_graph, '-p', self.platform_json, '-S', self.hwsku_json, '-v', "PORT[\'Ethernet112\']"]
        output = self.run_script(argument)
        self.maxDiff = None
        expected = "{'index': '29', 'lanes': '112', 'description': 'Eth29/1', 'mtu': '9100', 'alias': 'Eth29/1', 'pfc_asym': 'off', 'speed': '25000', 'subport': '1', 'tpid': '0x8100'}"
        self.assertEqual(utils.to_dict(output.strip()), utils.to_dict(expected))

        argument = ['-m', self.platform_sample_graph, '-p', self.platform_json, '-S', self.hwsku_json, '-v', "PORT[\'Ethernet4\']"]
        output = self.run_script(argument)
        self.maxDiff = None
        expected = "{'index': '2', 'lanes': '4,5', 'description': 'Eth2/1', 'admin_status': 'up', 'mtu': '9100', 'alias': 'Eth2/1', 'pfc_asym': 'off', 'speed': '50000', 'subport': '1', 'tpid': '0x8100'}"
        print(output.strip())
        self.assertEqual(utils.to_dict(output.strip()), utils.to_dict(expected))

    # Check all Interface with it's proper configuration as per platform.json
    def test_platform_json_all_ethernet_interfaces(self):
        argument = ['-m', self.platform_sample_graph, '-p', self.platform_json, '-S', self.hwsku_json, '-v', "PORT"]
        output = self.run_script(argument)
        self.maxDiff = None

        sample_file = os.path.join(self.test_dir, 'sample_output', PLATFORM_OUTPUT_FILE)
        fh = open(sample_file, 'rb')
        fh_data = json.load(fh)
        fh.close()

        output_dict = ast.literal_eval(output.strip())
        expected = ast.literal_eval(json.dumps(fh_data))
        self.assertDictEqual(output_dict, expected)

    @mock.patch('portconfig.device_info.get_platform', mock.MagicMock(return_value=None))
    @mock.patch('portconfig.readJson', mock.MagicMock(return_value={INTF_KEY:{}}))
    @mock.patch('os.path.isfile', mock.MagicMock(return_value=True))
    def test_platform_json_no_interfaces(self):
        (ports, _, _) = get_port_config(port_config_file=self.platform_json)
        self.assertNotEqual(ports, None)
        self.assertEqual(ports, {})

    @mock.patch('portconfig.db_connect_configdb', return_value=None)
    @mock.patch('portconfig.device_info.get_localhost_info', return_value=None)
    def test_platform_json_asic_alias_maps(self, mock_localhost, mock_configdb):
        for asic_name in ('asic0', 'asic1'):
            ports, alias_map, asic_alias_map = get_port_config(
                port_config_file=self.platform_json,
                hwsku_config_file=self.hwsku_json, asic_name=asic_name)

            self.assertTrue(ports)
            self.assertEqual(asic_alias_map, {
                port['alias']: name for name, port in ports.items()
            })
            for name, port in ports.items():
                # Both steps used by minigraph must resolve each breakout port.
                self.assertEqual(alias_map[port['alias']], name)
                self.assertEqual(alias_map[asic_alias_map[port['alias']]], name)

    @mock.patch('portconfig.db_connect_configdb', return_value=None)
    @mock.patch('portconfig.device_info.get_localhost_info', return_value=None)
    def test_platform_json_host_alias_maps(self, mock_localhost, mock_configdb):
        ports, alias_map, asic_alias_map = get_port_config(
            port_config_file=self.platform_json,
            hwsku_config_file=self.hwsku_json)

        self.assertTrue(ports)
        self.assertEqual(alias_map, {
            port['alias']: name for name, port in ports.items()
        })
        self.assertEqual(asic_alias_map, {})

    @mock.patch('portconfig.db_connect_configdb', return_value=None)
    @mock.patch('portconfig.device_info.get_localhost_info', return_value=None)
    @mock.patch('portconfig.parse_platform_json_file')
    def test_platform_json_preserves_asic_names(self, mock_parse,
                                              mock_localhost, mock_configdb):
        # Preserve explicit ASIC names if the JSON parser supplies them.
        mock_parse.return_value = (
            {'Ethernet0': {'alias': 'Eth1/1'},
             'Ethernet4': {'alias': 'Eth2/1', 'asic_port_name': 'Eth1-ASIC0'}},
            {'Eth1/1': 'Ethernet0', 'Eth2/1': 'Ethernet4'},
            {'Eth1/1': 'Eth0-ASIC0'})

        _, alias_map, asic_alias_map = get_port_config(
            port_config_file=self.platform_json,
            hwsku_config_file=self.hwsku_json, asic_name='asic0')

        self.assertEqual(asic_alias_map, {
            'Eth1/1': 'Eth0-ASIC0', 'Eth2/1': 'Eth1-ASIC0'
        })
        self.assertEqual(alias_map, {
            'Eth1/1': 'Ethernet0', 'Eth2/1': 'Ethernet4',
            'Eth0-ASIC0': 'Ethernet0', 'Eth1-ASIC0': 'Ethernet4'
        })

    # Check that FEC 'rs' is properly set for lanes with speed >= 50G per lane
    def test_fec_rs(self):
        # Ethernet0 is 1x100G
        argument = ['-m', self.platform_sample_graph, '-p', self.platform_json, '-S', self.hwsku_json, '-v', "PORT[\'Ethernet0\']"]
        output = self.run_script(argument)
        port_config = utils.to_dict(output.strip())
        self.assertIn('fec', port_config)
        self.assertEqual(port_config['fec'], 'rs')

        # Ethernet4 is 2x50G
        argument = ['-m', self.platform_sample_graph, '-p', self.platform_json, '-S', self.hwsku_json, '-v', "PORT[\'Ethernet4\']"]
        output = self.run_script(argument)
        port_config = utils.to_dict(output.strip())
        self.assertNotIn('fec', port_config)

    # Check FEC logic with custom platform.json
    def test_fec_rs_custom(self):
        test_platform_json = {
            "interfaces": {
                "Ethernet200": {
                    "index": "50,50,50,50,50,50,50,50",
                    "lanes": "200,201,202,203,204,205,206,207",
                    "breakout_modes": {
                        "8x800G": ["Eth50/1", "Eth50/2", "Eth50/3", "Eth50/4", "Eth50/5", "Eth50/6", "Eth50/7", "Eth50/8"]
                    }
                },
                "Ethernet208": {
                    "index": "51,51,51,51",
                    "lanes": "208,209,210,211",
                    "breakout_modes": {
                        "4x25G": ["Eth51/1", "Eth51/2", "Eth51/3", "Eth51/4"]
                    }
                }
            }
        }

        test_hwsku_json = {
            "interfaces": {
                "Ethernet200": {"default_brkout_mode": "8x800G"},
                "Ethernet208": {"default_brkout_mode": "4x25G"},
            }
        }

        with mock.patch('portconfig.readJson') as mock_read_json:
            def side_effect(filename):
                if 'platform' in filename:
                    return test_platform_json
                elif 'hwsku' in filename:
                    return test_hwsku_json
                return None

            mock_read_json.side_effect = side_effect

            from portconfig import get_child_ports
            ports = get_child_ports("Ethernet200", "8x800G", "test_platform.json")
            self.assertIn('fec', ports['Ethernet200'])
            self.assertEqual(ports['Ethernet200']['fec'], 'rs')

            ports = get_child_ports("Ethernet208", "4x25G", "test_platform.json")
            self.assertNotIn('fec', ports['Ethernet208'])

    # Check FEC logic for edge cases around the 50G per lane threshold
    def test_fec_rs_for_edge_cases(self):
        test_platform_json = {
            "interfaces": {
                "Ethernet200": {
                    "index": "50,50",
                    "lanes": "200,201",
                    "breakout_modes": {
                        "1x100G": ["Eth50/1"], 
                        "2x50G": ["Eth50/1", "Eth50/2"]
                    }
                },
                "Ethernet204": {
                    "index": "51,51",
                    "lanes": "204,205",
                    "breakout_modes": {
                        "1x102G": ["Eth51/1"]
                    }
                },
                "Ethernet208": {
                    "index": "52",
                    "lanes": "208",
                    "breakout_modes": {
                        "1x50G": ["Eth52/1"]
                    }
                },
                "Ethernet212": {
                    "index": "53",
                    "lanes": "212",
                    "breakout_modes": {
                        "1x49G": ["Eth53/1"]
                    }
                }
            }
        }

        test_hwsku_json = {
            "interfaces": {
                "Ethernet200": {"default_brkout_mode": "1x100G"},
                "Ethernet204": {"default_brkout_mode": "1x102G"},
                "Ethernet208": {"default_brkout_mode": "1x50G"},
                "Ethernet212": {"default_brkout_mode": "1x49G"}
            }
        }

        with mock.patch('portconfig.readJson') as mock_read_json:
            def side_effect(filename):
                if 'platform' in filename:
                    return test_platform_json
                elif 'hwsku' in filename:
                    return test_hwsku_json
                return None

            mock_read_json.side_effect = side_effect

            from portconfig import get_child_ports
            ports = get_child_ports("Ethernet200", "1x100G", "test_platform.json")
            self.assertIn('fec', ports['Ethernet200'])
            self.assertEqual(ports['Ethernet200']['fec'], 'rs')

            ports = get_child_ports("Ethernet204", "1x102G", "test_platform.json")
            self.assertIn('fec', ports['Ethernet204'])
            self.assertEqual(ports['Ethernet204']['fec'], 'rs')

            ports = get_child_ports("Ethernet208", "1x50G", "test_platform.json")
            self.assertIn('fec', ports['Ethernet208'])
            self.assertEqual(ports['Ethernet208']['fec'], 'rs')

            ports = get_child_ports("Ethernet212", "1x49G", "test_platform.json")
            self.assertNotIn('fec', ports['Ethernet212'])

    @mock.patch('portconfig.readJson')
    def test_subport_for_mixed_width_breakout(self, mock_read_json):
        test_platform_json = {
            "interfaces": {
                "Ethernet192": {
                    "index": "25,25,25,25,25,25,25,25",
                    "lanes": "192,193,194,195,196,197,198,199",
                    "breakout_modes": {
                        "8x100G[50G]": [
                            "etp25a", "etp25b", "etp25c", "etp25d",
                            "etp25e", "etp25f", "etp25g", "etp25h"
                        ],
                        "4x100G[50G](4)+1x400G[200G](4)": [
                            "etp25a", "etp25b", "etp25c", "etp25d", "etp25e"
                        ],
                        "1x400G[200G](4)+4x100G[50G](4)": [
                            "etp25a", "etp25b", "etp25c", "etp25d", "etp25e"
                        ],
                        "2x400G[200G](4)+1x800G[400G](4)": [
                            "etp25a", "etp25b", "etp25c"
                        ]
                    }
                }
            }
        }
        mock_read_json.return_value = test_platform_json

        from portconfig import get_child_ports

        expected_subports = {
            "8x100G[50G]": ["1", "2", "3", "4", "5", "6", "7", "8"],
            "4x100G[50G](4)+1x400G[200G](4)": ["1", "2", "3", "4", "2"],
            "1x400G[200G](4)+4x100G[50G](4)": ["1", "5", "6", "7", "8"],
            # Exact mode from issue #29427 (Mellanox-SN6600)
            "2x400G[200G](4)+1x800G[400G](4)": ["1", "2", "2"]
        }

        for breakout_mode, expected in expected_subports.items():
            ports = get_child_ports("Ethernet192", breakout_mode, "test_platform.json")
            port_configs = [ports[name] for name in sorted(
                ports, key=lambda name: int(name.replace("Ethernet", "")))]
            self.assertEqual(
                [port["subport"] for port in port_configs],
                expected
            )

            for port in port_configs:
                lanes = [int(lane) for lane in port["lanes"].split(",")]
                subport_lane_offset = (
                    (int(port["subport"]) - 1) * len(lanes)
                )
                self.assertEqual(subport_lane_offset, lanes[0] - 192)

    @mock.patch('portconfig.readJson')
    def test_minimum_breakout(self, mock_read_json):
        from portconfig import get_child_ports

        test_platform_json = {"interfaces": {"Ethernet192": {
            "index": "25,25,25,25,25,25,25,25",
            "lanes": "192,193,194,195,196,197,198,199",
            "breakout_modes": {
                "8x100G[50G]": [f"etp25{suffix}" for suffix in "abcdefgh"],
                "1x50G(2)": ["etp25a"],
                "1x100G[40G]": ["etp25a"],
                "1x100G": "etp25",
                "4x25G(4)[10G,1G]": ["etp25a", "etp25b", "etp25c", "etp25d"],
                "1x400G[200G](4)+4x100G[50G](4)": [
                    "etp25a", "etp25b", "etp25c", "etp25d", "etp25e"]
            }
        }}}
        mock_read_json.return_value = test_platform_json

        children = get_child_ports("Ethernet192", "4x25G(4)[10G,1G]", "test_platform.json")
        self.assertEqual([port["subport"] for port in children.values()], ["1", "2", "3", "4"])
        self.assertEqual([port["lanes"] for port in children.values()], ["192", "193", "194", "195"])
        self.assertEqual(
            get_child_ports("Ethernet192", "4x25G (4)\t[10G] [1G]", "test_platform.json"), children)

        modes = test_platform_json["interfaces"]["Ethernet192"]["breakout_modes"]
        for entries in (list(modes.items()), list(reversed(list(modes.items())))):
            with mock.patch.dict(modes, dict(entries), clear=True):
                minimum = get_child_ports("Ethernet192", None, "test_platform.json", select_minimum=True)
                self.assertEqual(minimum["Ethernet192"]["alias"], "etp25a")
                self.assertEqual(minimum["Ethernet192"]["speed"], "100000")
        with mock.patch.dict(modes, {"1x100G": "etp25"}, clear=True):
            for select_minimum in (False, True):
                minimum = get_child_ports("Ethernet192", "1x100G", "test_platform.json",
                                          select_minimum=select_minimum)
                self.assertEqual(minimum["Ethernet192"]["alias"], "etp25")
                self.assertEqual(minimum["Ethernet192"]["subport"], "0")
                self.assertEqual(minimum["Ethernet192"]["lanes"], "192,193,194,195,196,197,198,199")
        with mock.patch.dict(test_platform_json["interfaces"]["Ethernet192"]["breakout_modes"],
                             {"2x100G": ["etp25a", "etp25b"]}, clear=True):
            with self.assertRaisesRegex(RuntimeError, r"explicit selection.*Ethernet192.*2x100G"):
                get_child_ports("Ethernet192", None, "test_platform.json", select_minimum=True)

        other_interface = dict(test_platform_json["interfaces"]["Ethernet192"],
                               breakout_modes={"1x100G": ["etp26"]})
        with mock.patch.dict(test_platform_json["interfaces"], {"Ethernet200": other_interface}):
            ports, _, _ = get_port_config(source=(None, "test_platform.json", None))
            self.assertEqual(set(ports), {"Ethernet192", "Ethernet200"})

    def test_invalid_selection(self):
        mode_error = r"Ethernet20.*Supported modes:"
        with tempfile.TemporaryDirectory() as directory:
            selection = os.path.join(directory, 'hwsku.json')
            source = (None, self.platform_json, selection)
            for mode in (None, 42, 'invalid', '1xG[40G]', '1x100G[40G] (4)\njunk', '3x25G'):
                with self.subTest(mode=mode):
                    with open(selection, 'w') as config:
                        json.dump({'interfaces': {'Ethernet20': {'default_brkout_mode': mode}}}, config)
                    with self.assertRaisesRegex(RuntimeError, mode_error):
                        get_port_config(hwsku_config_file=selection, source=source)

    @mock.patch('os.path.isfile')
    def test_platform_hwsku_file_fallback(self, mock_isfile):
        from portconfig import get_breakout_mode, get_hwsku_file_name

        for directory in (os.path.join('/usr/share/sonic/device', 'test-platform'),
                          '/usr/share/sonic/platform'):
            path = os.path.join(directory, 'hwsku.json')
            mock_isfile.side_effect = {path}.__contains__
            self.assertEqual(get_hwsku_file_name(platform='test-platform'), path)
            self.assertIsNone(get_breakout_mode(
                platform='test-platform', port_config_file=self.platform_json))
