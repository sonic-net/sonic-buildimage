import sys
from unittest.mock import MagicMock

from . import swsscommon_test

sys.modules["swsscommon"] = swsscommon_test
swsscommon_test.swsscommon.CFG_BGP_NEIGHBOR_TABLE_NAME = "BGP_NEIGHBOR"

from bgpcfgd.directory import Directory
from bgpcfgd.managers_bgp_l3vpn import BgpGlobalsL3vpnMgr, BgpNeighborAfL3vpnMgr
from swsscommon import swsscommon


def _mgr(cls):
    common = {
        "directory": Directory(),
        "cfg_mgr": MagicMock(),
        "constants": {},
    }
    return cls(common, "CONFIG_DB", "BGP_GLOBALS" if cls is BgpGlobalsL3vpnMgr else "BGP_NEIGHBOR_AF")


def _pushed(mgr):
    cmds = []
    for call in mgr.cfg_mgr.push_list.call_args_list:
        cmds.extend(call.args[0])
    return cmds


def test_vrf_locator_waits_for_default_instance():
    mgr = _mgr(BgpGlobalsL3vpnMgr)
    assert mgr.set_handler("Vrf1", {
        "local_asn": "65100",
        "srv6_locator": "loc-u",
        "sid_vpn_per_vrf_export_explicit": "fcbb:bbbb:1:46::",
    })
    cmds = _pushed(mgr)
    assert " sid vpn per-vrf export explicit fcbb:bbbb:1:46::" in cmds
    assert not any("locator" in cmd for cmd in cmds)
    assert mgr.default_ready is False

    mgr.cfg_mgr.push_list.reset_mock()
    assert mgr.set_handler("default", {"local_asn": "65100", "srv6_locator": "loc-u"})
    cmds = _pushed(mgr)
    assert "router bgp 65100" in cmds
    assert "router bgp 65100 vrf Vrf1" in cmds
    assert "  locator loc-u" in cmds
    assert cmds.index("router bgp 65100") < cmds.index("router bgp 65100 vrf Vrf1")


def test_locator_rename_deletes_the_old_name_first_and_skips_unchanged():
    mgr = _mgr(BgpGlobalsL3vpnMgr)
    mgr.set_handler("default", {"local_asn": "65100"})
    mgr.set_handler("Vrf1", {"local_asn": "65100", "srv6_locator": "loc-u"})
    mgr.cfg_mgr.push_list.reset_mock()

    mgr.set_handler("Vrf1", {"local_asn": "65100", "srv6_locator": "loc-c"})
    cmds = _pushed(mgr)
    assert "  no locator loc-u" in cmds
    assert cmds.index("  no locator loc-u") < cmds.index("  locator loc-c")

    mgr.cfg_mgr.push_list.reset_mock()
    mgr.set_handler("Vrf1", {"local_asn": "65100", "srv6_locator": "loc-c"})
    mgr.cfg_mgr.push_list.assert_not_called()


def test_delete_locator_and_sid_and_the_vrf_instance():
    mgr = _mgr(BgpGlobalsL3vpnMgr)
    mgr.set_handler("default", {"local_asn": "65100"})
    mgr.set_handler("Vrf1", {
        "local_asn": "65100",
        "srv6_locator": "loc-u",
        "sid_vpn_per_vrf_export_explicit": "fcbb:bbbb:1:46::",
    })
    mgr.cfg_mgr.push_list.reset_mock()
    mgr.set_handler("Vrf1", {"local_asn": "65100"})
    cmds = _pushed(mgr)
    assert "  no locator loc-u" in cmds
    assert " no sid vpn per-vrf export" in cmds
    assert not any(cmd.strip().startswith("locator ") for cmd in cmds)

    mgr.cfg_mgr.push_list.reset_mock()
    mgr.del_handler("Vrf1")
    assert _pushed(mgr) == ["no router bgp 65100 vrf Vrf1"]


def test_metadata_asn_creates_the_default_instance_before_the_vrf_locator():
    mgr = _mgr(BgpGlobalsL3vpnMgr)
    mgr.directory.put("CONFIG_DB", swsscommon.CFG_DEVICE_METADATA_TABLE_NAME,
                      "localhost", {"bgp_asn": "65100"})
    mgr.set_handler("Vrf1", {"local_asn": "65100", "srv6_locator": "loc-u"})
    cmds = _pushed(mgr)
    assert "router bgp 65100" in cmds
    assert "  locator loc-u" in cmds
    assert cmds.index("router bgp 65100") < cmds.index("  locator loc-u")


def test_encapsulation_srv6_only_on_vpn_and_ignores_unicast_knobs():
    mgr = _mgr(BgpNeighborAfL3vpnMgr)
    mgr.directory.put("CONFIG_DB", "BGP_GLOBALS", "default", {"local_asn": "65100"})
    mgr.directory.put("CONFIG_DB", "BGP_NEIGHBOR", "default|20.0.0.1", {"asn": "65200", "admin_status": "up"})

    assert mgr.set_handler("default|20.0.0.1|ipv4_unicast", {
        "admin_status": "up",
        "encapsulation_srv6": "true",
        "send_default_route": "true",
        "cap_orf": "receive",
    })
    mgr.cfg_mgr.push_list.assert_not_called()

    assert mgr.set_handler("default|20.0.0.1|ipv4_vpn", {
        "admin_status": "up",
        "encapsulation_srv6": "true",
        "send_default_route": "true",
        "cap_orf": "receive",
    })
    cmds = _pushed(mgr)
    text = "\n".join(cmds)
    assert " neighbor 20.0.0.1 remote-as 65200" in cmds
    assert " address-family ipv4 vpn" in cmds
    assert "  neighbor 20.0.0.1 activate" in cmds
    assert "  neighbor 20.0.0.1 encapsulation-srv6" in cmds
    assert "default-originate" not in text
    assert "capability" not in text
    assert "orf" not in text

    mgr.cfg_mgr.push_list.reset_mock()
    mgr.set_handler("default|20.0.0.1|ipv4_vpn", {
        "admin_status": "up",
        "encapsulation_srv6": "false",
    })
    cmds = _pushed(mgr)
    assert cmds == [
        "router bgp 65100",
        " address-family ipv4 vpn",
        "  no neighbor 20.0.0.1 encapsulation-srv6",
        " exit-address-family",
        "exit",
    ]


def test_interface_neighbor_uses_the_interface_remote_as_form():
    mgr = _mgr(BgpNeighborAfL3vpnMgr)
    mgr.directory.put("CONFIG_DB", "BGP_GLOBALS", "default", {"local_asn": "65100"})
    mgr.directory.put("CONFIG_DB", "BGP_NEIGHBOR", "default|Ethernet0", {"asn": "65200"})
    assert mgr.set_handler("default|Ethernet0|ipv6_vpn", {
        "admin_status": "up",
        "encapsulation_srv6": "true",
    })
    assert " neighbor Ethernet0 interface remote-as 65200" in _pushed(mgr)


def test_sid_replace_withdraws_the_old_sid():
    mgr = _mgr(BgpGlobalsL3vpnMgr)
    mgr.set_handler("default", {
        "local_asn": "65100",
        "sid_vpn_per_vrf_export_explicit": "fcbb:bbbb:1:46::",
    })
    mgr.cfg_mgr.push_list.reset_mock()
    mgr.set_handler("default", {
        "local_asn": "65100",
        "sid_vpn_per_vrf_export_explicit": "fcbb:bbbb:1:47::",
    })
    cmds = _pushed(mgr)
    assert cmds.index(" no sid vpn per-vrf export") < cmds.index(
        " sid vpn per-vrf export explicit fcbb:bbbb:1:47::")


def test_restart_does_not_resend_a_locator_bgpd_already_has():
    mgr = _mgr(BgpGlobalsL3vpnMgr)
    mgr.cfg_mgr.frr.get_config.return_value = "\n".join([
        "router bgp 65100",
        "router bgp 65100 vrf Vrf1",
        " segment-routing srv6",
        "  locator loc-u",
        " exit",
        "exit",
    ])
    mgr.set_handler("default", {"local_asn": "65100"})
    mgr.cfg_mgr.push_list.reset_mock()
    mgr.set_handler("Vrf1", {"local_asn": "65100", "srv6_locator": "loc-u"})
    assert not any(cmd.strip().startswith("locator ") or cmd.strip().startswith("no locator")
                   for cmd in _pushed(mgr))


def test_neighbor_af_waits_until_the_neighbor_and_asn_exist():
    mgr = _mgr(BgpNeighborAfL3vpnMgr)
    assert mgr.set_handler("default|20.0.0.1|ipv6_vpn", {
        "admin_status": "up",
        "encapsulation_srv6": "true",
    }) is False
    mgr.cfg_mgr.push_list.assert_not_called()
