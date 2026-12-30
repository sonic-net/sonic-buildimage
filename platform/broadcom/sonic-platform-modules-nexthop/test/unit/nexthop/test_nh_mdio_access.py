"""Unit tests for the gearbox MDIO access library
(nh-5010/agera2_mdio/nh_mdio_access.c).
"""

import ctypes
import json
import os
import re
import subprocess
import sys
import threading

import pytest

_CWD = os.path.dirname(os.path.abspath(__file__))
MDIO_SRC_DIR = os.path.abspath(os.path.join(_CWD, "../../../nh-5010/agera2_mdio"))

SUCCESS = 0
FAILURE = -1
INVALID_PARAMETER = -5

PHY_ADDR = 0x1F
SOME_REG = (7 << 16) | 2


def _max_buses():
    """Track the library's bus count rather than restating it."""
    src = open(os.path.join(MDIO_SRC_DIR, "nh_mdio_access.c")).read()
    return int(re.search(r"#define\s+MDIO_MAX_BUSES\s+(\d+)", src).group(1))


MAX_BUSES = _max_buses()
ABSENT_BUS = MAX_BUSES - 1


def _ctx(bus, addr=PHY_ADDR):
    """Pack an address the way gearbox_config.json does: addr high, bus low."""
    return (addr << 16) | bus


@pytest.fixture(scope="module")
def mdio():
    subprocess.run(["make", "-C", MDIO_SRC_DIR], check=True,
                   stdout=subprocess.DEVNULL)

    lib = ctypes.CDLL(os.path.join(MDIO_SRC_DIR, "libgbsyncdaccess.so"))
    sig = [ctypes.c_uint64, ctypes.c_uint32, ctypes.c_uint32,
           ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
    for fn in (lib.mdio_read, lib.mdio_write):
        fn.restype = ctypes.c_int32
        fn.argtypes = sig
    return lib


def _u32(*values):
    return (ctypes.c_uint32 * max(len(values), 1))(*values)


def test_zero_register_count_is_rejected(mdio):
    assert mdio.mdio_read(_ctx(0), PHY_ADDR, SOME_REG, 0, _u32(0)) == INVALID_PARAMETER
    assert mdio.mdio_write(_ctx(0), PHY_ADDR, SOME_REG, 0, _u32(0)) == INVALID_PARAMETER


def test_null_payload_is_rejected(mdio):
    null = ctypes.cast(None, ctypes.POINTER(ctypes.c_uint32))

    assert mdio.mdio_read(_ctx(0), PHY_ADDR, SOME_REG, 1, null) == INVALID_PARAMETER
    assert mdio.mdio_write(_ctx(0), PHY_ADDR, SOME_REG, 1, null) == INVALID_PARAMETER


def test_bus_beyond_the_fd_table_is_rejected(mdio):
    """Out of range must be refused outright, never folded onto another bus.

    bus_fds[] is indexed by the bus, so an unchecked index reads past the
    table, and masking it into range would quietly drive a different PHY.
    """
    assert mdio.mdio_read(_ctx(MAX_BUSES), PHY_ADDR, SOME_REG, 1, _u32(0)) == INVALID_PARAMETER
    assert mdio.mdio_write(_ctx(MAX_BUSES), PHY_ADDR, SOME_REG, 1, _u32(0)) == INVALID_PARAMETER
    assert mdio.mdio_read(_ctx(MAX_BUSES + 5), PHY_ADDR, SOME_REG, 1, _u32(0)) == INVALID_PARAMETER


def test_absent_bus_node_fails(mdio):
    """In range but with no sysfs node: a plain failure, not a bad status.

    The build host has no /sys/class/mdio_bus at all, so any in-range bus is
    absent here; on a DUT every one of them exists.
    """
    assert mdio.mdio_read(_ctx(ABSENT_BUS), PHY_ADDR, SOME_REG, 1, _u32(0)) == FAILURE
    assert mdio.mdio_write(_ctx(ABSENT_BUS), PHY_ADDR, SOME_REG, 1, _u32(0)) == FAILURE


FAKE_SRC = os.path.join(_CWD, "fake_mdio_sysfs.c")
LIB_PATH = os.path.join(MDIO_SRC_DIR, "libgbsyncdaccess.so")


@pytest.fixture(scope="module")
def fake_sysfs(mdio, tmp_path_factory):
    """Build the fake driver; mdio is requested so the library is built too."""
    so = str(tmp_path_factory.mktemp("fake") / "fake_mdio_sysfs.so")
    subprocess.run([os.environ.get("CC", "gcc"), "-shared", "-fPIC", "-O2", "-o", so,
                    FAKE_SRC, "-ldl", "-lpthread"], check=True)
    return so


def _in_fake(fake_sysfs, scenario):
    """Run one scenario below in a child that has the fake driver preloaded."""
    env = dict(os.environ, LD_PRELOAD=fake_sysfs)
    out = subprocess.run([sys.executable, __file__, scenario, fake_sysfs, LIB_PATH],
                         env=env, check=True, capture_output=True, text=True).stdout
    return json.loads(out.splitlines()[-1])


def test_read_sends_the_ctx_address_and_register(fake_sysfs):
    r = _in_fake(fake_sysfs, "read_command")
    assert r == {"rc": SUCCESS, "val": 0xF7C6, "cmd": "read 0x1f 0x70002\n"}


def test_mdio_address_comes_from_ctx_not_device_addr(fake_sysfs):
    r = _in_fake(fake_sysfs, "address_from_ctx")
    assert r == {"rc": SUCCESS, "val": 0x1234, "cmd": "read 0x5 0x70002\n"}


def test_multi_register_read_walks_consecutive_registers(fake_sysfs):
    r = _in_fake(fake_sysfs, "multi_read")
    assert r == {"rc": SUCCESS, "vals": [0xA, 0xB, 0xC], "cmd": "read 0x1f 0x10002\n"}


def test_write_sends_each_value_and_reads_back(fake_sysfs):
    r = _in_fake(fake_sysfs, "write_readback")
    assert r == {"rc": SUCCESS, "cmd": "write 0x1f 0x18001 0xbeef\n",
                 "stored": [0xCAFE, 0xBEEF], "readback": [0xCAFE, 0xBEEF]}


def test_unparseable_reply_fails(fake_sysfs):
    assert _in_fake(fake_sysfs, "bad_reply") == {"rc": FAILURE}


def test_concurrent_reads_on_one_bus_get_their_own_values(fake_sysfs):
    """The driver keeps one last value per bus, so a read must hold the bus."""
    assert _in_fake(fake_sysfs, "concurrent") == {"failed": 0, "wrong": 0}


def test_recreated_bus_is_reopened(fake_sysfs):
    r = _in_fake(fake_sysfs, "reopen")
    assert r == {"before": SUCCESS, "after": SUCCESS, "val": 0x77, "opens": 2}


def _scenario(name, fake_path, lib_path):
    fake = ctypes.CDLL(fake_path)
    fake.fake_last_cmd.restype = ctypes.c_char_p
    fake.fake_get_reg.restype = ctypes.c_uint
    lib = ctypes.CDLL(lib_path)
    sig = [ctypes.c_uint64, ctypes.c_uint32, ctypes.c_uint32,
           ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
    for fn in (lib.mdio_read, lib.mdio_write):
        fn.restype = ctypes.c_int32
        fn.argtypes = sig

    def cmd(bus):
        return fake.fake_last_cmd(bus).decode()

    if name == "read_command":
        fake.fake_set_reg(3, PHY_ADDR, 0x70002, 0xF7C6)
        buf = _u32(0)
        rc = lib.mdio_read(_ctx(3), 0, 0x70002, 1, buf)
        return {"rc": rc, "val": buf[0], "cmd": cmd(3)}

    if name == "address_from_ctx":
        fake.fake_set_reg(2, 0x5, 0x70002, 0x1234)
        buf = _u32(0)
        rc = lib.mdio_read(_ctx(2, addr=0x5), PHY_ADDR, 0x70002, 1, buf)
        return {"rc": rc, "val": buf[0], "cmd": cmd(2)}

    if name == "multi_read":
        for i, v in enumerate((0xA, 0xB, 0xC)):
            fake.fake_set_reg(1, PHY_ADDR, 0x10000 + i, v)
        buf = _u32(0, 0, 0)
        rc = lib.mdio_read(_ctx(1), 0, 0x10000, 3, buf)
        return {"rc": rc, "vals": list(buf), "cmd": cmd(1)}

    if name == "write_readback":
        rc = lib.mdio_write(_ctx(4), 0, 0x18000, 2, _u32(0xCAFE, 0xBEEF))
        sent = cmd(4)
        buf = _u32(0, 0)
        lib.mdio_read(_ctx(4), 0, 0x18000, 2, buf)
        return {"rc": rc, "cmd": sent,
                "stored": [fake.fake_get_reg(4, PHY_ADDR, 0x18000 + i) for i in range(2)],
                "readback": list(buf)}

    if name == "bad_reply":
        fake.fake_force_reply(5, b"no such register\n")
        return {"rc": lib.mdio_read(_ctx(5), 0, 0x70002, 1, _u32(0))}

    if name == "concurrent":
        regs = {0x18B00: 0x5361, 0x18B01: 0x80A1}
        for reg, val in regs.items():
            fake.fake_set_reg(6, PHY_ADDR, reg, val)
        fake.fake_set_command_delay_us(50)
        counts = {"failed": 0, "wrong": 0}
        lock = threading.Lock()

        def reader(reg, val):
            failed = wrong = 0
            for _ in range(500):
                buf = _u32(0)
                if lib.mdio_read(_ctx(6), 0, reg, 1, buf) != SUCCESS:
                    failed += 1
                elif buf[0] != val:
                    wrong += 1
            with lock:
                counts["failed"] += failed
                counts["wrong"] += wrong

        threads = [threading.Thread(target=reader, args=item) for item in regs.items()]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return counts

    if name == "reopen":
        fake.fake_set_reg(7, PHY_ADDR, 0x70002, 0x77)
        before = lib.mdio_read(_ctx(7), 0, 0x70002, 1, _u32(0))
        fake.fake_recreate_bus(7)
        buf = _u32(0)
        after = lib.mdio_read(_ctx(7), 0, 0x70002, 1, buf)
        return {"before": before, "after": after, "val": buf[0], "opens": fake.fake_opens(7)}

    raise ValueError(name)


if __name__ == "__main__":
    print(json.dumps(_scenario(*sys.argv[1:4])))
