import unittest

from config_samples import generate_sample_config


class TestConfigSamples(unittest.TestCase):

    def test_empty_config_preserves_default_management_port(self):
        data = {
            'DEVICE_METADATA': {
                'localhost': {
                    'hostname': 'sonic',
                    'type': 'LeafRouter'
                }
            }
        }

        result = generate_sample_config(data, 'empty')

        self.assertEqual(result['MGMT_PORT'], {
            'eth0': {
                'alias': 'eth0',
                'admin_status': 'up',
                'description': 'Management Port'
            }
        })
