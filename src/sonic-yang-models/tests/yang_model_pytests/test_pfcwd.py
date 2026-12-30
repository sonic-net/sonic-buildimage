"""Test YANG validation of GLOBAL and per-port PFC watchdog settings."""

import pytest


def config(entries):
    return {
        'sonic-port:sonic-port': {'PORT': {'PORT_LIST': [
            {'name': 'Ethernet0', 'lanes': '0', 'speed': '100000', 'mtu': '9100'}]}},
        'sonic-pfcwd:sonic-pfcwd': {'PFC_WD': {'PFC_WD_LIST': entries}},
    }


@pytest.mark.parametrize('detection,restoration', [(20, 20), (7500, 60000)])
def test_global_timer_independent_of_poll_interval(yang_model, detection, restoration):
    yang_model.load_data(config([{'ifname': 'GLOBAL', 'POLL_INTERVAL': 1000,
                                 'detection_time': detection, 'restoration_time': restoration,
                                 'action': 'drop'}]))


@pytest.mark.parametrize('field', ['detection_time', 'restoration_time'])
def test_global_timers_must_be_paired(yang_model, field):
    yang_model.load_data(config([{'ifname': 'GLOBAL', field: 200}]),
                         'GLOBAL detection_time and restoration_time must be set together')


def test_global_alert_rejected(yang_model):
    yang_model.load_data(config([{'ifname': 'GLOBAL', 'action': 'alert'}]),
                         'GLOBAL action must be drop or forward')


def test_port_alert_preserved(yang_model):
    yang_model.load_data(config([{'ifname': 'Ethernet0', 'detection_time': 200, 'action': 'alert'}]))


@pytest.mark.parametrize('detection,restoration', [(20, 20), (7500, 60000)])
def test_port_timer_boundaries(yang_model, detection, restoration):
    yang_model.load_data(config([{'ifname': 'Ethernet0', 'detection_time': detection,
                                  'restoration_time': restoration}]))


@pytest.mark.parametrize('ifname', ['Ethernet0', 'GLOBAL'])
@pytest.mark.parametrize('field,value', [
    ('detection_time', 19), ('detection_time', 7501),
    ('restoration_time', 19), ('restoration_time', 60001),
])
def test_timer_outside_range(yang_model, ifname, field, value):
    entry = {'ifname': ifname, 'detection_time': 200, 'restoration_time': 200}
    entry[field] = value
    yang_model.load_data(config([entry]), f'value "{value}" is out of the allowed range')


def test_port_poll_interval_constraint_preserved(yang_model):
    yang_model.load_data(config([{'ifname': 'GLOBAL', 'POLL_INTERVAL': 1000},
                                {'ifname': 'Ethernet0', 'detection_time': 200}]),
                         'detection_time must be greater than or equal to POLL_INTERVAL')
