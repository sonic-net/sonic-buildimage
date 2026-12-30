import json
import os
import unittest

from jinja2 import Environment, FileSystemLoader


class TestQosPeerClassification(unittest.TestCase):
    def setUp(self):
        template_dir = os.path.abspath(os.path.join(
            os.path.dirname(__file__), '../../../files/build_templates'))
        env = Environment(loader=FileSystemLoader([
            os.path.dirname(__file__), template_dir]))
        env.globals['template_exists'] = lambda name: False
        env.filters['sort_by_port_index'] = lambda ports: ports.sort()
        self.template = env.get_template('qos_peer_classification.j2')

    def render(self, local_type, peer_type):
        context = {
            'asic_type': 'mellanox',
            'PORT': {'Ethernet0': {}, 'Ethernet8': {}, 'Ethernet16': {}},
            'DEVICE_METADATA': {'localhost': {'type': local_type}},
            'DEVICE_NEIGHBOR': {
                'Ethernet0': {'name': 'tor'},
                'Ethernet8': {'name': 'spine'},
                'Ethernet16': {'name': 'peer'},
            },
            'DEVICE_NEIGHBOR_METADATA': {
                'tor': {'type': 'ToRRouter'},
                'spine': {'type': 'SpineRouter'},
                'peer': {'type': peer_type},
            },
        }
        if peer_type is None:
            del context['DEVICE_NEIGHBOR_METADATA']['peer']
        return json.loads(self.template.render(context))

    def assert_direction(self, config, port, direction):
        self.assertEqual(config['PORT_QOS_MAP'][port]['tc_to_queue_map'], direction)
        self.assertEqual(config['QUEUE'][port + '|0']['scheduler'],
                         'scheduler_q0_' + direction)

    def test_leaf_peer_coverage(self):
        for local_type in ('LeafRouter', 'BackEndLeafRouter'):
            for peer_type in ('LeafRouter', 'BackEndLeafRouter', 'ToRRouter',
                              'BackEndToRRouter', 'Server', 'Unknown', None):
                with self.subTest(local_type=local_type, peer_type=peer_type):
                    config = self.render(local_type, peer_type)
                    self.assertEqual(set(config['PORT_QOS_MAP']),
                                     {'Ethernet0', 'Ethernet8', 'Ethernet16'})
                    self.assert_direction(config, 'Ethernet0', 'downlink')
                    self.assert_direction(config, 'Ethernet8', 'uplink')
                    self.assert_direction(config, 'Ethernet16', 'downlink')

    def test_leaf_spine_peer_remains_uplink(self):
        for local_type in ('LeafRouter', 'BackEndLeafRouter'):
            for peer_type in ('SpineRouter', 'BackEndSpineRouter'):
                with self.subTest(local_type=local_type, peer_type=peer_type):
                    self.assert_direction(self.render(local_type, peer_type),
                                          'Ethernet16', 'uplink')

    def test_tor_peer_directions_unchanged(self):
        for peer_type, direction in (('LeafRouter', 'uplink'),
                                     ('BackEndLeafRouter', 'uplink'),
                                     ('ToRRouter', 'downlink')):
            with self.subTest(peer_type=peer_type):
                self.assert_direction(self.render('ToRRouter', peer_type),
                                      'Ethernet16', direction)
