#!/usr/bin/env python3
"""Focused resolver-script tests run by the sonic-config-engine wheel target."""

import os
import stat
import subprocess
import sys
import tempfile
import unittest

if sys.version_info[0] < 3:
    raise unittest.SkipTest("resolver-script tests require Python 3")

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "files" / "image_config" / "resolv-config" / "resolv-config.sh"
PRECEDENCE = ROOT / "files" / "image_config" / "resolv-config" / "00-dns-search-precedence"


class ResolverScriptTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        (self.path / "interface").mkdir()
        (self.path / "bin").mkdir()
        self.link = self.path / "resolv.conf.link"
        self.target = self.path / "resolv.conf"
        self.template = self.path / "resolv.conf.j2"
        self.template.touch()

        self._command("sonic-db-dump", """#!/bin/bash
if [[ -n "$TEST_REDIS_FAIL" && "$*" == *"$TEST_REDIS_FAIL"* ]]; then exit 9; fi
case "$*" in
    *MGMT_INTERFACE*) printf '%s\\n' "$TEST_MGMT" ;;
    *DNS_NAMESERVER*) printf '%s\\n' "$TEST_DNS" ;;
    *DNS_OPTIONS*) printf '%s\\n' "$TEST_OPTIONS" ;;
esac
""")
        self._command("sonic-cfggen", """#!/bin/bash
if [[ "$TEST_CFGGEN_FAIL" == 1 ]]; then exit 11; fi
file=${3#*,}
printf '%s' "$TEST_RENDERED" > "$file"
""")
        self._command("resolvconf", """#!/bin/bash
printf '%s\\n' "$*" >> "$TEST_RESOLVCONF_LOG"
if [[ "$TEST_RESOLVCONF_FAIL" == "$*" ]]; then exit 7; fi
""")
        self._command("mv", """#!/bin/bash
if [[ "$TEST_MV_FAIL" == "static" && "${@: -1}" == "mgmt.static" ]]; then exit 4; fi
exec /bin/mv "$@"
""")

    def _command(self, name, body):
        path = self.path / "bin" / name
        path.write_text(body)
        path.chmod(0o755)

    def _run(self, nameservers="{}", options="{}", rendered="", cfggen_fail="0",
             redis_fail="", resolvconf_fail="", mv_fail=""):
        env = dict(os.environ)
        env.update({
            "PATH": str(self.path / "bin") + os.pathsep + env.get("PATH", ""),
            "RESOLV_CONFIG_WORKDIR": str(self.path),
            "RESOLV_CONFIG_RESOLVCONF": str(self.path / "bin" / "resolvconf"),
            "RESOLV_CONFIG_RESOLV_CONF": str(self.link),
            "RESOLV_CONFIG_RESOLV_CONF_TARGET": str(self.target),
            "RESOLV_CONFIG_TEMPLATE": str(self.template),
            "TEST_RESOLVCONF_LOG": str(self.path / "calls"),
            "TEST_MGMT": "{}",
            "TEST_DNS": nameservers,
            "TEST_OPTIONS": options,
            "TEST_RENDERED": rendered,
            "TEST_CFGGEN_FAIL": cfggen_fail,
            "TEST_REDIS_FAIL": redis_fail,
            "TEST_RESOLVCONF_FAIL": resolvconf_fail,
            "TEST_MV_FAIL": mv_fail,
        })
        subprocess.run(["bash", str(SCRIPT), "start"], env=env, check=True)

    def test_dhcp_nameservers_survive_options_add_and_delete(self):
        dhcp = self.path / "interface" / "eth0.dhclient"
        dhcp.write_text("nameserver 192.0.2.1\n")
        self._run(options='{"DNS_OPTIONS|GLOBAL": {"search": ["example.com"]}}',
                  rendered="search example.com\n")
        self.assertEqual(dhcp.read_text(), "nameserver 192.0.2.1\n")
        self.assertEqual((self.path / "interface" / "mgmt.options").read_text(),
                         "search example.com\n")
        self.assertTrue(self.link.is_symlink())
        self._run()
        self.assertFalse((self.path / "interface" / "mgmt.options").exists())
        self.assertEqual(dhcp.read_text(), "nameserver 192.0.2.1\n")

    def _libc_merge(self, names):
        # Debian resolvconf 1.94 interface-order lists eth0.ip6.dhclient, then
        # eth0.dhclient, then the catch-all mgmt.options. libc keeps the first
        # search token and the nameserver lines.
        nameservers = []
        searches = []
        others = []
        for name in names:
            for line in (self.path / "interface" / name).read_text().splitlines():
                parts = line.split()
                if not parts or line.lstrip().startswith("#"):
                    continue
                if parts[0] == "nameserver":
                    for token in parts[1:]:
                        if token not in nameservers and len(nameservers) < 3:
                            nameservers.append(token)
                elif parts[0] in ("search", "domain"):
                    for token in parts[1:]:
                        if token not in searches:
                            searches.append(token)
                else:
                    others.append(line)
        lines = ["nameserver {}".format(token) for token in nameservers]
        if searches:
            lines.append("search " + " ".join(searches))
        lines.extend(others)
        return "\n".join(lines) + "\n"

    def _apply_precedence(self, resolv):
        env = dict(os.environ)
        env["RESOLV_DNS_OPTIONS_FILE"] = str(self.path / "interface" / "mgmt.options")
        env["RESOLV_DNS_RESOLV_FILE"] = str(resolv)
        subprocess.run(["bash", str(PRECEDENCE)], env=env, check=True)
        self.assertEqual(stat.S_IMODE(resolv.stat().st_mode), 0o644)
        self.assertTrue(os.access(str(resolv), os.R_OK))

    def test_configured_search_precedes_dhcp_lease_after_renew(self):
        dhcp = self.path / "interface" / "eth0.dhclient"
        v6 = self.path / "interface" / "eth0.ip6.dhclient"
        dhcp.write_text("nameserver 192.0.2.1\nsearch lease.example\n")
        v6.write_text("nameserver 2001:db8::1\nsearch v6lease.example\n")
        self._run(options='{"DNS_OPTIONS|GLOBAL": {"search": ["admin.example"]}}',
                  rendered="search admin.example\n")
        self.assertEqual(dhcp.read_text(), "nameserver 192.0.2.1\nsearch lease.example\n")
        self.assertEqual(v6.read_text(), "nameserver 2001:db8::1\nsearch v6lease.example\n")

        order = ["eth0.dhclient", "mgmt.options"]
        resolv = self.path / "resolv.conf.merged"
        resolv.write_text(self._libc_merge(order))
        os.chmod(str(resolv), 0o644)
        self.assertEqual(
            resolv.read_text(),
            "nameserver 192.0.2.1\nsearch lease.example admin.example\n",
        )
        self._apply_precedence(resolv)
        self.assertEqual(
            resolv.read_text(),
            "nameserver 192.0.2.1\nsearch admin.example lease.example\n",
        )

        dhcp.write_text("nameserver 192.0.2.1\nsearch newlease.example\n")
        resolv.write_text(self._libc_merge(order))
        self._apply_precedence(resolv)
        self.assertEqual(
            resolv.read_text(),
            "nameserver 192.0.2.1\nsearch admin.example newlease.example\n",
        )

        order = ["eth0.ip6.dhclient", "eth0.dhclient", "mgmt.options"]
        resolv.write_text(self._libc_merge(order))
        self._apply_precedence(resolv)
        self.assertEqual(
            resolv.read_text(),
            "nameserver 2001:db8::1\nnameserver 192.0.2.1\n"
            "search admin.example v6lease.example newlease.example\n",
        )

    def test_precedence_hook_leaves_resolver_without_configured_search(self):
        resolv = self.path / "resolv.conf.merged"
        original = "nameserver 192.0.2.1\nsearch lease.example\n"
        resolv.write_text(original)
        os.chmod(str(resolv), 0o644)
        self._apply_precedence(resolv)
        self.assertEqual(resolv.read_text(), original)

    def test_static_dns_replaces_options_record_then_restores_dhcp(self):
        dhcp = self.path / "interface" / "eth0.dhclient"
        dhcp.write_text("nameserver 192.0.2.1\n")
        self._run(options='{"DNS_OPTIONS|GLOBAL": {"search": ["example.com"]}}',
                  rendered="search example.com\n")
        self._run(nameservers='{"DNS_NAMESERVER|198.51.100.1": {}}',
                  options='{"DNS_OPTIONS|GLOBAL": {"search": ["example.com"]}}',
                  rendered="nameserver 198.51.100.1\nsearch example.com\n")
        self.assertFalse((self.path / "interface" / "mgmt.options").exists())
        self.assertFalse(dhcp.exists())
        self.assertTrue((self.path / "eth0.dhclient").exists())
        self.assertEqual((self.path / "interface" / "mgmt.static").read_text(),
                         "nameserver 198.51.100.1\nsearch example.com\n")
        self.assertEqual(stat.S_IMODE((self.path / "interface" / "mgmt.static").stat().st_mode),
                         0o644)
        self._run()
        self.assertTrue(dhcp.exists())
        self.assertFalse((self.path / "interface" / "mgmt.static").exists())

    def test_render_failure_restores_resolver_updates(self):
        (self.path / "interface" / "eth0.dhclient").write_text("nameserver 192.0.2.1\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self._run(options='{"DNS_OPTIONS|GLOBAL": {"search": ["example.com"]}}',
                      cfggen_fail="1")
        self.assertEqual((self.path / "calls").read_text().splitlines(),
                         ["--disable-updates", "--enable-updates"])

    def test_failed_redis_lookups_keep_dhcp_and_exit_nonzero(self):
        dhcp = self.path / "interface" / "eth0.dhclient"
        dhcp.write_text("nameserver 192.0.2.1\n")
        for table in ("MGMT_INTERFACE", "DNS_NAMESERVER", "DNS_OPTIONS"):
            with self.subTest(table=table):
                with self.assertRaises(subprocess.CalledProcessError) as error:
                    self._run(redis_fail=table)
                self.assertEqual(error.exception.returncode, 1)
                self.assertEqual(dhcp.read_text(), "nameserver 192.0.2.1\n")
                self.assertFalse((self.path / "calls").exists())

    def test_failed_redis_lookup_keeps_existing_static_record(self):
        static = self.path / "interface" / "mgmt.static"
        static.write_text("nameserver 198.51.100.1\n")
        (self.path / "eth0.dhclient").write_text("nameserver 192.0.2.1\n")
        for table in ("MGMT_INTERFACE", "DNS_NAMESERVER", "DNS_OPTIONS"):
            with self.subTest(table=table):
                with self.assertRaises(subprocess.CalledProcessError) as error:
                    self._run(redis_fail=table)
                self.assertEqual(error.exception.returncode, 1)
                self.assertEqual(static.read_text(), "nameserver 198.51.100.1\n")
                self.assertTrue((self.path / "eth0.dhclient").exists())
                self.assertFalse((self.path / "interface" / "eth0.dhclient").exists())
                self.assertFalse((self.path / "calls").exists())

    def test_static_render_failure_preserves_dhcp_and_enables_updates(self):
        dhcp = self.path / "interface" / "eth0.dhclient"
        dhcp.write_text("nameserver 192.0.2.1\n")
        self.target.write_text("nameserver 192.0.2.1\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self._run(nameservers='{"DNS_NAMESERVER|198.51.100.1": {}}', cfggen_fail="1")
        self.assertEqual(dhcp.read_text(), "nameserver 192.0.2.1\n")
        self.assertEqual(self.target.read_text(), "nameserver 192.0.2.1\n")
        self.assertFalse((self.path / "interface" / "mgmt.static").exists())
        self.assertEqual(list(self.path.glob("mgmt.static.*")), [])
        self.assertEqual((self.path / "calls").read_text().splitlines(),
                         ["--disable-updates", "--enable-updates"])

    def test_static_render_failure_preserves_previous_static_record(self):
        static = self.path / "interface" / "mgmt.static"
        static.write_text("nameserver 198.51.100.1\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self._run(nameservers='{"DNS_NAMESERVER|198.51.100.2": {}}', cfggen_fail="1")
        self.assertEqual(static.read_text(), "nameserver 198.51.100.1\n")
        self.assertEqual(list(self.path.glob("mgmt.static.*")), [])
        self.assertEqual((self.path / "calls").read_text().splitlines(),
                         ["--disable-updates", "--disable-updates"])

    def test_static_promotion_failure_preserves_dhcp_and_options(self):
        dhcp = self.path / "interface" / "eth0.dhclient"
        options = self.path / "interface" / "mgmt.options"
        dhcp.write_text("nameserver 192.0.2.1\n")
        options.write_text("search example.com\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self._run(nameservers='{"DNS_NAMESERVER|198.51.100.1": {}}',
                      rendered="nameserver 198.51.100.1\n", mv_fail="static")
        self.assertEqual(dhcp.read_text(), "nameserver 192.0.2.1\n")
        self.assertEqual(options.read_text(), "search example.com\n")
        self.assertFalse((self.path / "interface" / "mgmt.static").exists())
        self.assertEqual(list(self.path.glob("mgmt.static.*")), [])
        self.assertEqual((self.path / "calls").read_text().splitlines(),
                         ["--disable-updates", "--enable-updates"])

    def test_static_update_failure_disables_updates_again(self):
        dhcp = self.path / "interface" / "eth0.dhclient"
        dhcp.write_text("nameserver 192.0.2.1\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self._run(nameservers='{"DNS_NAMESERVER|198.51.100.1": {}}',
                      rendered="nameserver 198.51.100.1\n", resolvconf_fail="-u")
        self.assertFalse(dhcp.exists())
        self.assertTrue((self.path / "eth0.dhclient").exists())
        self.assertEqual((self.path / "interface" / "mgmt.static").read_text(),
                         "nameserver 198.51.100.1\n")
        self.assertEqual((self.path / "calls").read_text().splitlines(),
                         ["--disable-updates", "--enable-updates", "-u", "--disable-updates"])


if __name__ == "__main__":
    unittest.main()
