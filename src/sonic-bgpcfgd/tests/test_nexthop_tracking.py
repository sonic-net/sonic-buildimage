from unittest.mock import MagicMock, patch

import pytest

from bgpcfgd.directory import Directory
from . import swsscommon_test

import sys
sys.modules["swsscommon"] = swsscommon_test

from bgpcfgd import manager, managers_nexthop_tracking
from bgpcfgd.managers_nexthop_tracking import NexthopTrackingMgr

DEVICE_METADATA = managers_nexthop_tracking.swsscommon.CFG_DEVICE_METADATA_TABLE_NAME


def constructor(cloudtype=""):
    common_objs = {
        'directory': Directory(),
        'cfg_mgr':   MagicMock(),
        'tf':        MagicMock(),
        'constants': {},
    }
    if cloudtype is not None:
        common_objs['directory'].put("CONFIG_DB", DEVICE_METADATA, "localhost",
                                     {"cloudtype": cloudtype} if cloudtype else {})
    return NexthopTrackingMgr(common_objs, "CONFIG_DB", "NEXTHOP_TRACKING")


def pushed(m):
    return [cmd for call in m.cfg_mgr.push_list.call_args_list for cmd in call[0][0]]


def test_default_vrf_set():
    m = constructor()
    assert m.set_handler("default", {"ipv4_resolve_via_default": "false",
                                     "ipv6_resolve_via_default": "true"})
    assert pushed(m) == ["no ip nht resolve-via-default", "ipv6 nht resolve-via-default"]


@pytest.mark.parametrize("cloudtype, ipv4_cmd", [
    ("", "ip nht resolve-via-default"),
    ("Private", "ip nht resolve-via-default"),
    ("Public", "no ip nht resolve-via-default"),
])
def test_default_vrf_defaults(cloudtype, ipv4_cmd):
    """A field that is not set, or a deleted entry, gets the boot default."""
    m = constructor(cloudtype)
    m.set_handler("default", {"ipv6_resolve_via_default": "true"})
    assert pushed(m) == [ipv4_cmd, "ipv6 nht resolve-via-default"]

    m.cfg_mgr.push_list.reset_mock()
    m.del_handler("default")
    assert pushed(m) == [ipv4_cmd, "no ipv6 nht resolve-via-default"]


def test_user_vrf():
    m = constructor("Public")
    m.set_handler("Vrf_blue", {"ipv4_resolve_via_default": "false"})
    assert pushed(m) == ["vrf Vrf_blue", " no ip nht resolve-via-default",
                         " ipv6 nht resolve-via-default", "exit-vrf"]

    m.cfg_mgr.push_list.reset_mock()
    m.del_handler("Vrf_blue")
    assert pushed(m) == ["vrf Vrf_blue", " ip nht resolve-via-default",
                         " ipv6 nht resolve-via-default", "exit-vrf"]


def test_set_waits_for_device_metadata():
    """A row replayed before DEVICE_METADATA|localhost is deferred, so the cloudtype default is right."""
    m = constructor(None)
    m.handler("default", manager.swsscommon.SET_COMMAND, {"ipv6_resolve_via_default": "true"})
    assert pushed(m) == []

    m.directory.put("CONFIG_DB", DEVICE_METADATA, "localhost", {"cloudtype": "Public"})
    assert pushed(m) == ["no ip nht resolve-via-default", "ipv6 nht resolve-via-default"]


@patch('bgpcfgd.managers_nexthop_tracking.log_err')
def test_invalid_value(mocked_log_err):
    m = constructor()
    m.set_handler("default", {"ipv4_resolve_via_default": "yes",
                              "ipv6_resolve_via_default": "false"})
    assert pushed(m) == ["no ipv6 nht resolve-via-default"]
    mocked_log_err.assert_called_with(
        "NexthopTrackingMgr: invalid ipv4_resolve_via_default value 'yes' for VRF default")
