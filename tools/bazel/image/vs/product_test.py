"""Read actual default VS installer formats and installed product identities."""
import argparse
from debian.deb822 import Deb822
from sonic_apt import dependencies
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import tempfile
import zipfile


def digest(stream, algorithm='sha256'):
    value = hashlib.new(algorithm)
    for block in iter(lambda: stream.read(1 << 20), b''): value.update(block)
    return value.hexdigest()


class Region(io.RawIOBase):
    def __init__(self, source, start, size): self.source, self.start, self.size, self.position = source, start, size, 0
    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.position
    def seek(self, offset, whence=0):
        self.position = offset + (self.position if whence == 1 else self.size if whence == 2 else 0)
        if self.position < 0: raise ValueError('seek before installer payload')
        return self.position
    def read(self, size=-1):
        size = min(self.size - self.position, size) if size >= 0 else self.size - self.position
        self.source.seek(self.start + self.position); result = self.source.read(max(size, 0)); self.position += len(result)
        return result


parser = argparse.ArgumentParser()
parser.add_argument("--asic-config-checksum", type=Path, required=True)
parser.add_argument("--container-host-files", nargs="+", required=True)
for name in ('image', 'squashfs', 'docker', 'kernel', 'containers', 'identity', 'fips', 'version', 'variant', 'unsquashfs', 'expected-host', 'localedef', 'hft-settings', 'hft-service-script'):
    parser.add_argument('--' + name, required=True)
parser.add_argument('--enable-fips', action='store_true')
parser.add_argument('--image-reference', action='append', required=True)
parser.add_argument('--include-dhcp-server', action='store_true')
parser.add_argument('--kubernetes-master', action='store_true')
a = parser.parse_args()
kernel, spec, identity = [json.loads(Path(path).read_text()) for path in (a.kernel, a.containers, a.identity)]
version = Path(a.version).read_text().strip(); release = kernel['kernel_release']
selected = {name: value for name, value in spec['containers'].items() if value['installed']}
# Native VS also includes Redfish, which Make normally ships only for Aspeed.
assert len(selected) == 30 and {'docker-hft', 'docker-sonic-redfish'} <= selected.keys(), 'incomplete native VS profile'
if a.include_dhcp_server:
    selected['docker-dhcp-server'] = spec['containers']['docker-dhcp-server']
image_repositories = dict(reference.split('=', 1) for reference in a.image_reference)
# Independently reviewed original Make selection: one-image.mk:8-12 uses
# installed debug archives with runtime fallback; docker-dash-engine.mk keeps
# its debug companion outside the installer family.
expected_repositories = {name: name + ('-dbg' if a.variant == 'debug' else '') for name in selected}
expected_repositories['docker-dash-engine'] = 'docker-dash-engine'
assert image_repositories == expected_repositories, 'selected OCI repositories differ from the native VS product profile'
with tarfile.open(a.docker) as store:
    repositories = json.load(store.extractfile('image/overlay2/repositories.json'))['Repositories']
    master_tags = {
        **{"k8s.gcr.io/" + name: "v1.22.2" for name in
           ("kube-apiserver", "kube-controller-manager", "kube-scheduler", "kube-proxy")},
        "k8s.gcr.io/pause": "3.5",
        "k8s.gcr.io/coredns/coredns": "v1.8.4",
        "k8s.gcr.io/etcd": "3.5.0-0",
        "kubernetesui/metrics-scraper": "v1.0.8",
        "kubernetesui/dashboard": "v2.7.0",
    } if a.kubernetes_master else {}
    mirror_tags = {"publicmirror.azurecr.io/" + name.removeprefix("k8s.gcr.io/"): tag for name, tag in master_tags.items()}
    assert set(repositories) == set(image_repositories.values()) | set(master_tags) | set(mirror_tags)
    for name, tag in master_tags.items():
        image_id = repositories[name][name + ':' + tag]
        mirror = 'publicmirror.azurecr.io/' + name.removeprefix('k8s.gcr.io/')
        assert image_id.startswith('sha256:') and repositories[mirror][mirror + ':' + tag] == image_id
    for name in selected:
        repository = image_repositories[name]
        tags = repositories[repository]
        assert tags[repository + ':latest'] == tags[repository + ':' + version]
        image_id = tags[repository + ':latest'].removeprefix('sha256:')
        configuration = json.load(store.extractfile('image/overlay2/imagedb/content/sha256/' + image_id))
        assert configuration['architecture'] == 'amd64' and configuration['os'] == 'linux'


def cat(path):
    return subprocess.check_output([a.unsquashfs, '-cat', a.squashfs, path], stderr=subprocess.PIPE)

# Check the finished SquashFS, including swssloglevel which overlays a package
# binary and the three different PMON host commands backed by the same script.
with tempfile.TemporaryDirectory() as directory:
    expected = {}
    for archive_path in a.container_host_files:
        with tarfile.open(archive_path) as archive:
            for entry in archive:
                if entry.isfile():
                    expected[entry.name.removeprefix('./')] = (entry.mode, archive.extractfile(entry).read())
    assert 'usr/bin/vtysh' in expected
    root = Path(directory) / 'squashfs'
    subprocess.run([a.unsquashfs, '-no-progress', '-no-xattrs', '-d', str(root), a.squashfs, *expected], check=True)
    for path, (mode, contents) in expected.items():
        installed = root / path
        assert stat.S_IMODE(installed.stat().st_mode) == mode, path
        assert installed.read_bytes() == contents, path

# The installer exposes the platform-common module as a standalone host command.
bmc_command = 'usr/bin/bmc_fw_update.py'
assert cat(bmc_command) == cat('usr/local/lib/python3.13/dist-packages/sonic_platform_base/bmc_fw_update.py')
bmc_listing = subprocess.check_output([a.unsquashfs, '-lln', a.squashfs, bmc_command], text=True)
assert any(line.split()[:2] == ['-rwxr-xr-x', '0/0'] and line.endswith('/' + bmc_command)
           for line in bmc_listing.splitlines()), bmc_command
# The pinned python-ipmi wheel supplies both the BMC client and its command.
assert cat('usr/local/lib/python3.13/dist-packages/pyipmi/ipmitool.py')
assert cat('usr/local/bin/ipmitool.py').splitlines()[0] == b'#!/usr/bin/python3'

features = json.loads(cat('etc/sonic/init_cfg.json'))['FEATURE']
if a.include_dhcp_server:
    assert features['dhcp_server']['state'] == 'disabled'
    assert features['dhcp_server']['support_syslog_rate_limit'] == 'False'
    assert b'dhcp_server' in cat('usr/lib/systemd/system/dhcp_server.service')
    for command in ('config', 'show', 'clear'):
        assert cat('usr/local/lib/python3.13/dist-packages/' + command + '/plugins/dhcp-server.py')
else:
    assert 'dhcp_server' not in features

# Decode the actual libc archive with the same selected Trixie tool ABI.
with tempfile.TemporaryDirectory() as temporary:
    locale_archive = Path(temporary) / 'usr/lib/locale/locale-archive'
    locale_archive.parent.mkdir(parents=True)
    locale_archive.write_bytes(cat('usr/lib/locale/locale-archive'))
    locales = subprocess.check_output([a.localedef, '--list-archive', '--prefix=' + temporary], text=True).splitlines()
    assert 'en_US.utf8' in locales
assert cat('etc/machine-id') == b'', 'each VM needs a fresh systemd machine ID'
dbus_id = subprocess.check_output([a.unsquashfs, '-lln', a.squashfs, 'var/lib/dbus/machine-id'])
assert b'-> /etc/machine-id' in dbus_id
localtime = subprocess.check_output([a.unsquashfs, '-lln', a.squashfs, 'etc/localtime'])
assert b'-> /usr/share/zoneinfo/Etc/UTC' in localtime
assert cat('usr/share/zoneinfo/Etc/UTC').startswith(b'TZif')
assert b'LANG=en_US.UTF-8' in cat('etc/locale.conf')
assert any(line.split() == ['en_US.UTF-8', 'UTF-8'] for line in cat('etc/locale.gen').decode().splitlines())
locale_link = subprocess.check_output([a.unsquashfs, '-lln', a.squashfs, 'etc/default/locale'])
assert b'-> ../locale.conf' in locale_link

# The separately mounted /var/log can start empty on a new disk.
assert cat('etc/systemd/system/auditd.service.d/log-directory.conf') == (
    b'[Service]\nLogsDirectory=audit\nLogsDirectoryMode=0750\n'
)

rsyslog_unit = cat('usr/lib/systemd/system/rsyslog.service').splitlines()
assert [line for line in rsyslog_unit if line.startswith(b'ExecStart=')] == [b'ExecStart=/usr/sbin/rsyslogd -n']
assert b'check process rsyslog with pidfile /var/run/rsyslogd.pid' in cat('etc/monit/conf.d/sonic-host').splitlines()

# The DB integrity command and the schema validator it imports ship together.
assert cat('usr/local/bin/check_db_integrity.py')
assert cat('usr/local/lib/python3.13/dist-packages/jsonschema/validators.py')

# Debian ships a second Scapy under /usr/lib. The pinned SONiC wheel has priority.
scapy_site = 'usr/local/lib/python3.13/dist-packages/'
assert cat(scapy_site + 'scapy/VERSION').strip() == b'2.6.1.dev0'
assert b'Version: 2.6.1.dev0' in cat(scapy_site + 'scapy-2.6.1.dev0.dist-info/METADATA').splitlines()
assert cat('usr/local/bin/scapy').splitlines()[0] == b'#!/usr/bin/python3'

# build_debian.sh:54,111-113 configures fresh-image hostname and loopback names.
assert cat('etc/hostname').decode().strip() == 'sonic'
hosts = [line.split('#', 1)[0].split() for line in cat('etc/hosts').decode().splitlines()]
loopback_names = {name for fields in hosts if fields and fields[0] == '127.0.0.1' for name in fields[1:]}
assert {'sonic', 'localhost'} <= loopback_names

# Warm upgrades compare this file with the checksum made by the Debian build's
# generator. Check the installed bytes, including its 40-hex-digit format.
expected_asic_checksum = a.asic_config_checksum.read_bytes()
assert re.fullmatch(rb'[0-9a-f]{40}\n', expected_asic_checksum)
assert cat('etc/sonic/asic_config_checksum') == expected_asic_checksum

# The VS host records three minutes of process command lines when bootchart is enabled.
assert cat('etc/systemd/bootchart.conf').splitlines() == [
    b'[Bootchart]', b'Samples=4500', b'Frequency=25', b'Cmdline=yes',
]

# The build information commands and trusted APT key are shipped in the host DEB.
hooks_link = subprocess.check_output([a.unsquashfs, '-lln', a.squashfs, 'usr/sbin/collect_version_files'])
assert b'-> ../../usr/local/share/buildinfo/scripts/collect_version_files' in hooks_link
assert hashlib.sha256(cat('etc/apt/trusted.gpg.d/microsoft.asc')).hexdigest() == '2fa9c05d591a1582a9aba276272478c262e95ad00acf60eaee1644d93941e3c6'

os_release = cat('usr/lib/os-release')
assert b'ID=debian' in os_release and b'VERSION_ID="13"' in os_release
paragraphs = [dict(fields) for fields in Deb822.iter_paragraphs(cat('var/lib/dpkg/status').decode().splitlines())]
status = {fields['Package']: fields for fields in paragraphs}
if a.kubernetes_master:
    for package in ("kubelet", "kubectl", "kubeadm"):
        assert status[package]["Version"] == "1.22.2-00"
    for package in ("cri-tools", "cri-dockerd", "kubernetes-cni", "hyperv-daemons", "xmlstarlet", "parted", "netcat-openbsd"):
        assert status[package]["Status"] == "install ok installed"
    assert b"/usr/bin/kubernetes_master_entrance.sh" in cat("usr/lib/systemd/system/kubernetes_master_entrance.service")
    assert b"/bin/nc.openbsd" in cat("var/lib/dpkg/alternatives/nc")
    for module in ("azure/identity/__init__.py", "azure/keyvault/secrets/__init__.py",
                   "azure/storage/blob/__init__.py", "kubernetes/__init__.py",
                   "statsd/__init__.py", "OpenSSL/__init__.py"):
        assert cat("usr/local/lib/python3.13/dist-packages/" + module)
    for unit in ("kubelet.service", "kubernetes_master_entrance.service"):
        link = subprocess.check_output([a.unsquashfs, "-lln", a.squashfs, "etc/systemd/system/multi-user.target.wants/" + unit])
        assert b" -> " in link
else:
    assert "kubeadm" not in status
assert len(status) == len(paragraphs), 'duplicate final Debian package identities'
if a.variant == 'debug':
    assert cat('usr/bin/perf')[:4] == b'\x7fELF'
    assert b'Running DEBUG image' in cat('etc/motd')
    assert b'-v /src:/src:ro -v /debug:/debug:rw' in cat('usr/bin/database.sh')
    with tarfile.open(fileobj=io.BytesIO(cat('src/sonic_src.tar.gz')), mode='r|gz') as sources:
        source_paths = {entry.name for entry in sources if entry.isfile()}
    assert "src/sonic-sairedis/SAI/meta/saimetadata.c" in source_paths
    components = {Path(name).parts[1] for name in source_paths}
    assert {'iccpd', 'libraries', 'libnl3', 'libteam', 'lldpd', 'lm-sensors', 'openssh', 'sflow', 'snmpd',
            'sonic-dash-api', 'sonic-eventd', 'sonic-frr', 'sonic-p4rt', 'sonic-sairedis', 'sonic-swss',
            'sonic-swss-common', 'sonic-sysmgr', 'tacacs', 'wpasupplicant'} <= components

# Reuse Debian relationship/version parsing over the final installed state.
# This checks required package availability independently of production sources.
dependency_check = dependencies.validate({name: dependencies.package_from_fields(fields, origin='final VS SquashFS ' + name)
                                           for name, fields in status.items()}, architecture='amd64')
assert dependency_check['status'] == 'satisfied'
assert all(fields['Status'] == 'install ok installed' for fields in status.values())
expected_host = json.loads(Path(a.expected_host).read_text())
required = {package for group in expected_host['groups'] for package in group['packages']}
assert required <= set(status), 'missing mainline source packages: ' + ','.join(sorted(required - set(status)))
# Independently fixed original dh_installsystemd units catch missing payloads even
# when a producer's control metadata still reports the package installed.
unit_expectations = expected_host['host_service_units']['files']
unit_listing = subprocess.check_output([a.unsquashfs, '-lln', a.squashfs, *unit_expectations], text=True)
for path, expected in unit_expectations.items():
    assert hashlib.sha256(cat(path)).hexdigest() == expected['sha256'], path + ': original unit bytes differ'
    rows = [line.split() for line in unit_listing.splitlines() if line.split() and line.split()[-1] == 'squashfs-root/' + path]
    assert len(rows) == 1 and rows[0][0] == stat.filemode(stat.S_IFREG | int(expected['mode'], 8)) and rows[0][1] == str(expected['uid']) + '/' + str(expected['gid']), path + ': original unit mode/owner differs'
for package, expected in expected_host['versions'].items():
    assert status[package]['Version'] == expected, package + ': mainline source version differs'
for package in json.loads(Path(a.fips).read_text()):
    assert status[package['package']]['Version'] == package['version'], package['package']
assert status['initramfs-tools']['Version'] == '0.142' and status['initramfs-tools-core']['Version'] == '0.142'
assert 'sonic-platform-vs' not in status, 'platform module remains a lazy installer package'
sonic = dict(line.split(':', 1) for line in cat('etc/sonic/sonic_version.yml').decode().splitlines() if ':' in line)
for key, expected in {'build_version': version, 'kernel_version': release, 'commit_id': identity['commit_id'], 'branch': identity['branch'], 'built_by': identity['built_by'], 'build_date': identity['build_date'], 'build_number': identity['build_number']}.items():
    assert sonic[key].strip().strip("'\"") == expected, key
shadow = next(line.split(':') for line in cat('etc/shadow').decode().splitlines() if line.startswith('admin:'))
users = json.loads(cat('etc/sonic/default_users.json'))
assert users['admin']['password'] == shadow[1] and shadow[1].startswith('$y$')
assert int(shadow[2]) == identity['lastchg_day']
hft = json.loads(cat('etc/sonic/init_cfg.json'))['FEATURE']['hft']
assert hft['state'] == 'disabled' and hft['auto_restart'] == 'enabled'
assert hft['has_global_scope'] is False and hft['has_per_asic_scope'] == 'True'
assert b'hft@.service' in cat('etc/sonic/generated_services.conf').splitlines()
assert b'-> /dev/null' in subprocess.check_output([a.unsquashfs, '-lln', a.squashfs, 'etc/systemd/system/hft.service'])
assert cat('etc/sonic/hft/hft.env') == Path(a.hft_settings).read_bytes()
assert cat('usr/local/bin/hft.sh') == Path(a.hft_service_script).read_bytes()
assert b'--cap-add=NET_ADMIN' in cat('usr/bin/hft.sh')
for instance in ('', '@'):
    unit = cat(f'usr/lib/systemd/system/hft{instance}.service')
    dependency = 'swss@%i.service' if instance else 'swss.service'
    assert ('After=' + dependency).encode() in unit
    assert b'ExecStart=/usr/local/bin/hft.sh wait' in unit
packages = json.loads(cat('var/lib/sonic-package-manager/packages.json'))
assert set(packages) == {value['manifest']['package']['name'] for value in selected.values()}
for repository, value in selected.items():
    record = packages[value['manifest']['package']['name']]
    assert record['repository'] == image_repositories[repository]
    assert record['built-in'] == (not value['local_package'])
for name, target in [('vmlinuz', 'boot/vmlinuz-' + release), ('initrd.img', 'boot/initrd.img-' + release)]:
    listing = subprocess.check_output([a.unsquashfs, '-lln', a.squashfs, name])
    assert ('-> ' + target).encode() in listing
assert cat('usr/lib/modules/' + release + '/modules.dep')
assert cat('var/lib/kdump/latest_sysctls-' + release) == cat('etc/kdump/sysctl.conf')
assert int(cat('var/lib/kdump/size_initrd.img-' + release)) > 0

with Path(a.image).open('rb') as source:
    header = bytearray()
    while True:
        line = source.readline(); header.extend(line)
        assert line
        if line == b'exit_marker\n': break
    start = source.tell(); size = int(re.search(rb'^payload_image_size=(\d+)$', header, re.M)[1])
    assert Path(a.image).stat().st_size == start + size
    assert digest(Region(source, start, size), 'sha1') == re.search(rb'^payload_sha1=([0-9a-f]+)$', header, re.M)[1].decode()
    with tarfile.open(fileobj=Region(source, start, size), mode='r:') as outer:
        script = outer.extractfile('installer/install.sh').read()
        assert ('image_version="' + version + '"').encode() in script
        expected_cmdline = b'sonic_fips=1' if a.enable_fips else b''
        assert b'extra_cmdline_linux=' + expected_cmdline in script.splitlines()
        # installer/install.sh:read_conf_file accepts an unterminated final line.
        machine_conf = outer.extractfile('installer/machine.conf').read().decode()
        assert dict(line.split('=', 1) for line in machine_conf.splitlines()) == {
            'machine': 'vs', 'platform': 'x86_64-vs-r0',
        }
        assert 'x86_64-kvm_x86_64-r0' in outer.extractfile('installer/platforms_asic').read().decode().splitlines()
        with zipfile.ZipFile(outer.extractfile('installer/fs.zip')) as payload:
            assert all(not member.flag_bits & 8 for member in payload.infolist())
            assert payload.getinfo('fs.squashfs').compress_type == zipfile.ZIP_STORED
            with payload.open('fs.squashfs') as installed, Path(a.squashfs).open('rb') as expected:
                assert digest(installed) == digest(expected)
            for record in kernel['boot'].values():
                with payload.open(record['path']) as member: assert digest(member) == record['sha256']
            assert payload.getinfo('boot/initrd.img-' + release).file_size > 0
            with gzip.GzipFile(fileobj=payload.open('platform.tar.gz')) as platform, tarfile.open(fileobj=platform, mode='r|') as archive:
                entries = list(archive)
                assert sum(member.isfile() and member.name.endswith('.deb') for member in entries) == 5
                lazy = next(member for member in entries if member.name.endswith('/sonic-platform-vs_1.0_amd64.deb') and member.issym())
                assert lazy.linkname == '../common/sonic-platform-vs_1.0_amd64.deb'
            docker = payload.open('dockerfs.tar.gz') if 'dockerfs.tar.gz' in payload.namelist() else outer.extractfile('installer/dockerfs.tar.gz')
            with gzip.GzipFile(fileobj=docker) as installed, Path(a.docker).open('rb') as expected:
                assert digest(installed) == digest(expected)
print(f'{a.variant} VS AMD64 Trixie FIPS DASH installer: {len(selected)} containers, source identities, kernel/crash artifacts and nested formats passed')
