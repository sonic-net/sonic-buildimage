"""pmon_daemon_select.py, and the render of supervisord.conf around it.

docker_init.j2 runs `pmon_daemon_select.py select`, renders
docker-pmon.supervisord.conf.j2 with sonic-cfggen reading the selection after
the platform's pmon_daemon_control.json, then runs `report`. These tests run
the same steps with this tree's sonic-cfggen; a JSON file read last stands in
for -d (CONFIG_DB), whose tables share no name with the template's keys.
"""

import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import textwrap
from unittest import TestCase, mock

import tests.common_utils as utils

TEST_DIR = os.path.dirname(os.path.realpath(__file__))
PMON_DIR = os.path.join(TEST_DIR, '..', '..', '..', 'dockers', 'docker-platform-monitor')
TEMPLATE = os.path.join(PMON_DIR, 'docker-pmon.supervisord.conf.j2')

_spec = importlib.util.spec_from_file_location('pmon_daemon_select', os.path.join(PMON_DIR, 'pmon_daemon_select.py'))
pds = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pds)

# What docker_init passes with -a on a Python 3 platform.
CONFVAR = {'HAVE_SENSORS_CONF': 0, 'HAVE_FANCONTROL_CONF': 0, 'API_VERSION': 3,
           'IS_MODULAR_CHASSIS': 0, 'IS_SWITCH_BMC': 0}
DUALTOR = {'DEVICE_METADATA': {'localhost': {'subtype': 'DualToR'}}}
# device/virtual/x86_64-kvm_x86_64-r0/pmon_daemon_control.json
KVM = {'skip_ledd': True, 'skip_xcvrd': True, 'skip_pcied': True, 'skip_psud': True,
       'skip_syseepromd': True, 'skip_thermalctld': True, 'skip_ycabled': False}
# A platform that opts the other daemons into Rust (#29860).
RUST_PLATFORM = dict({'use_rust_' + d: True for d in pds.PLATFORM_API_DAEMONS},
                     **{'platform_api_' + d: 'native' for d in pds.PLATFORM_API_DAEMONS})
PYTHON_YCABLED = 'nice -n -20 python3 /usr/local/bin/ycabled'
RUST = {'implementation': 'rust'}
PYTHON = {'implementation': 'python'}
# The daemons whose Rust choice docker-pmon.supervisord.conf.j2 implements.
# #29860 implements the others: whichever of it and this lands second adds them.
TEMPLATE_RUST_DAEMONS = ('ycabled',)
RUST_YCABLED = 'nice -n -20 /usr/bin/ycabled'
# This tree's sonic-cfggen, for docker_init to run as pmon does: -d takes
# CONFIG_DB from a file. The database registry that its connector looks up is
# the suite's, as a build host has none.
CFGGEN_FROM_DB = """
import json, os, runpy, sys
from unittest import mock
from swsscommon import swsscommon

script, config_db = sys.argv[1:3]
sys.path.insert(0, os.path.dirname(script))
sys.argv = [script] + sys.argv[3:]
swsscommon.SonicDBConfig.initializeGlobalConfig(
    os.path.join(os.path.dirname(script), 'tests', 'mock_tables', 'database_global.json'))
cfggen = runpy.run_path(script)
connector = cfggen['ConfigDBPipeConnector']
with open(config_db) as f, mock.patch.object(connector, 'connect'), \\
        mock.patch.object(connector, 'get_config', return_value=json.load(f)):
    cfggen['main']()
"""


def resolve(rows=None, control=None, installed=lambda daemon: True):
    warnings = []
    decisions = pds.resolve(rows or {}, control or {}, installed, warnings.append)
    return decisions, warnings


def decision(implementation, source, platform_api='pyo3', reason=''):
    return {'implementation': implementation, 'platform_api': platform_api, 'source': source, 'reason': reason}


def state(implementation, source, platform_api='', reason='', read=None):
    """A STATE_DB row; read is the PMON_DAEMON entry pmon read for the daemon."""
    read = read or {}
    return {'implementation': implementation, 'platform_api': platform_api, 'source': source, 'reason': reason,
            'config_db_implementation': read.get('implementation', ''),
            'config_db_platform_api': read.get('platform_api', '')}


class TestResolve(TestCase):

    def test_implementation_precedence(self):
        # CONFIG_DB implementation, the platform's use_rust_psud -> what runs, and why
        cases = [
            (None, None, 'python', 'default'),
            (None, False, 'python', 'platform'),
            (None, True, 'rust', 'platform'),
            ('python', None, 'python', 'config_db'),
            ('python', True, 'python', 'config_db'),
            ('rust', None, 'rust', 'config_db'),
            ('rust', False, 'rust', 'config_db'),
        ]
        for configured, platform, implementation, source in cases:
            with self.subTest(configured=configured, platform=platform):
                rows = {'psud': {'implementation': configured}} if configured else {}
                control = {} if platform is None else {'use_rust_psud': platform}
                decisions, warnings = resolve(rows, control)
                self.assertEqual(decisions['psud'], decision(implementation, source))
                self.assertEqual(warnings, [])

    def test_platform_api_precedence(self):
        # CONFIG_DB platform_api, the platform's platform_api_pcied -> the platform API
        cases = [
            (None, None, 'pyo3'),
            (None, 'native', 'native'),
            ('pyo3', 'native', 'pyo3'),
            ('native', None, 'native'),
            ('native', 'pyo3', 'native'),
        ]
        for configured, platform, platform_api in cases:
            with self.subTest(configured=configured, platform=platform):
                rows = {'pcied': {'platform_api': configured}} if configured else {}
                control = {'use_rust_pcied': True}
                if platform:
                    control['platform_api_pcied'] = platform
                decisions, _ = resolve(rows, control)
                # A row that sets only platform_api keeps the platform's implementation.
                self.assertEqual(decisions['pcied'], decision('rust', 'platform', platform_api))

    def test_ycabled_has_no_platform_api(self):
        decisions, warnings = resolve({'ycabled': {'implementation': 'rust', 'platform_api': 'native'}})
        self.assertEqual(decisions['ycabled'], decision('rust', 'config_db', platform_api=''))
        self.assertEqual(len(warnings), 1)
        self.assertIn('PMON_DAEMON|ycabled', warnings[0])

    def test_rust_not_installed_runs_python(self):
        for rows, control, source in (({'stormond': {'implementation': 'rust'}}, {}, 'config_db'),
                                      ({}, {'use_rust_stormond': True}, 'platform')):
            with self.subTest(source=source):
                decisions, _ = resolve(rows, control, installed=lambda daemon: daemon != 'stormond')
                self.assertEqual(decisions['stormond'], decision('python', source, reason='rust_not_installed'))

    def test_bad_values_are_ignored(self):
        rows = {'psud': {'implementation': 'go', 'platform_api': 'python'}, 'xcvrd': {'implementation': 'rust'}}
        decisions, warnings = resolve(rows, {'use_rust_psud': True, 'platform_api_psud': 'native'})
        # The platform's choice stands for each ignored field.
        self.assertEqual(decisions['psud'], decision('rust', 'platform', 'native'))
        self.assertNotIn('xcvrd', decisions)
        self.assertEqual(len(warnings), 3)
        for text in ("'go'", "'python'", 'PMON_DAEMON|xcvrd'):
            self.assertTrue(any(text in warning for warning in warnings), text)

    def test_template_keys(self):
        rows = {'ycabled': {'implementation': 'rust'}, 'psud': {'platform_api': 'native'}}
        decisions, _ = resolve(rows)
        keys = pds.template_keys(decisions, rows)
        self.assertIs(keys['use_rust_ycabled'], True)
        self.assertNotIn('platform_api_ycabled', keys)
        self.assertIs(keys['use_rust_psud'], False)
        self.assertEqual(keys['platform_api_psud'], 'native')
        self.assertEqual(keys[pds.SELECTION_KEY], {'decisions': decisions, 'configured': {
            'psud': {'implementation': '', 'platform_api': 'native'},
            'ycabled': {'implementation': 'rust', 'platform_api': ''},
        }})


class TestReport(TestCase):

    CONF = textwrap.dedent('''\
        [program:psud]
        command=/usr/bin/psud --platform-api native
        priority=8

        [program:thermalctld]
          command=/usr/bin/thermalctld --thermal-monitor-initial-interval 5 --platform-api pyo3
        priority=10

        [program:syseepromd]
        command=python2 /usr/local/bin/syseepromd

        [program:stormond]
        command=/usr/local/bin/stormond

        [program:ycabled]
        command=bash -c "sleep 30 && nice -n -20 /usr/bin/ycabled"

        [program:pcied]
        command=/usr/local/bin/pcied

        [eventlistener:supervisor-proc-exit-listener]
        command=/usr/bin/chassisd
        ''')

    def test_state_rows_follow_the_rendered_conf(self):
        rows = {'psud': {'implementation': 'rust', 'platform_api': 'native'}, 'ycabled': {'implementation': 'rust'},
                'stormond': {'implementation': 'rust'}, 'chassisd': {'implementation': 'rust'},
                'xcvrd': {'implementation': 'rust'}}
        control = {'use_rust_thermalctld': True, 'use_rust_syseepromd': True}
        decisions, _ = resolve(rows, control)
        self.assertEqual(pds.state_rows(decisions, pds.rendered_commands(self.CONF), rows), {
            'psud': state('rust', 'config_db', 'native', read=rows['psud']),
            'thermalctld': state('rust', 'platform', 'pyo3'),
            # The template runs a daemon in Python 2 on a Python 2 platform API.
            'syseepromd': state('python', 'platform', reason='python2_platform_api'),
            # A template without the daemon's Rust choice.
            'stormond': state('python', 'config_db', reason='not_supported', read=rows['stormond']),
            'ycabled': state('rust', 'config_db', read=rows['ycabled']),
            'pcied': state('python', 'default'),
            # Configured, and not run here: an event listener is no program.
            'chassisd': state('', 'config_db', reason='not_running', read=rows['chassisd']),
            # Configured, and no daemon pmon can switch.
            'xcvrd': state('', 'config_db', reason='not_switchable', read=rows['xcvrd']),
        })


class TestRender(TestCase):

    def setUp(self):
        self.work = tempfile.mkdtemp(prefix='pmon-daemon-select-')
        self.addCleanup(shutil.rmtree, self.work)
        self.script = utils.cfggen_command(os.path.join(TEST_DIR, '..', 'sonic-cfggen'))

    def write(self, name, data):
        path = os.path.join(self.work, name)
        with open(path, 'w') as f:
            json.dump(data, f)
        return path

    def cfggen(self, *json_files, template=TEMPLATE, data=CONFVAR):
        args = []
        for path in json_files:
            args += ['-j', path]
        return subprocess.check_output(self.script + args + ['-a', json.dumps(data), '-t', template]).decode()

    def render(self, control, config_db, installed=lambda daemon: True, confvar=CONFVAR):
        """docker_init's steps: (supervisord.conf, {program: command}, STATE_DB rows)."""
        rows = config_db.get('PMON_DAEMON', {})
        decisions, _ = resolve(rows, control, installed)
        conf = self.cfggen(self.write('control.json', control),
                           self.write('selection.json', pds.template_keys(decisions, rows)),
                           self.write('config_db.json', config_db), data=confvar)
        for block in re.split(r'^\[program:', conf, flags=re.M)[1:]:
            directives = [line.strip().split('=', 1)[0] for line in block.splitlines() if '=' in line]
            # Under trim_blocks, a command= line that ends in a block tag would
            # swallow the directive after it.
            self.assertEqual(directives.count('command'), 1, block)
            self.assertIn('priority', directives, block)
        commands = pds.rendered_commands(conf)
        return conf, commands, pds.state_rows(decisions, commands, rows)

    def test_no_rows_render_as_before(self):
        for control in ({}, KVM, RUST_PLATFORM, {'delay_ycabled': True}, {'use_rust_ycabled': True}):
            for config_db in ({}, DUALTOR):
                with self.subTest(control=control, config_db=config_db):
                    conf, _, _ = self.render(control, config_db)
                    self.assertEqual(conf, self.cfggen(self.write('control.json', control),
                                                       self.write('config_db.json', config_db)))

    def test_ycabled(self):
        rust = {'PMON_DAEMON': {'ycabled': {'implementation': 'rust'}}}
        python = {'PMON_DAEMON': {'ycabled': {'implementation': 'python'}}}
        cases = [
            ({}, {}, PYTHON_YCABLED, state('python', 'default')),
            ({}, rust, RUST_YCABLED, state('rust', 'config_db', read=RUST)),
            ({'use_rust_ycabled': True}, {}, RUST_YCABLED, state('rust', 'platform')),
            ({'use_rust_ycabled': True}, python, PYTHON_YCABLED, state('python', 'config_db', read=PYTHON)),
            ({'delay_ycabled': True}, rust, 'bash -c "sleep 30 && {}"'.format(RUST_YCABLED),
             state('rust', 'config_db', read=RUST)),
            (KVM, rust, RUST_YCABLED, state('rust', 'config_db', read=RUST)),
        ]
        for control, config_db, command, row in cases:
            with self.subTest(control=control, config_db=config_db):
                _, commands, rows = self.render(control, dict(DUALTOR, **config_db))
                self.assertEqual(commands['ycabled'], command)
                self.assertEqual(rows['ycabled'], row)

    def test_ycabled_guards(self):
        rust = {'PMON_DAEMON': {'ycabled': {'implementation': 'rust'}}}
        _, commands, rows = self.render({}, dict(DUALTOR, **rust), installed=lambda daemon: False)
        self.assertEqual(commands['ycabled'], PYTHON_YCABLED)
        self.assertEqual(rows['ycabled'], state('python', 'config_db', reason='rust_not_installed', read=RUST))
        # CONFIG_DB never starts a daemon the platform does not run.
        for control, config_db in (({}, rust), ({'skip_ycabled': True}, dict(DUALTOR, **rust))):
            with self.subTest(control=control, config_db=config_db):
                _, commands, rows = self.render(control, config_db)
                self.assertNotIn('ycabled', commands)
                self.assertEqual(rows['ycabled'], state('', 'config_db', reason='not_running', read=RUST))

    def test_python2_platform_api(self):
        """On a Python 2 platform API, as on the virtual switch, the template
        runs psud in Python 2 whatever is asked, and ycabled as asked."""
        config_db = dict(DUALTOR, PMON_DAEMON={'psud': RUST, 'ycabled': RUST})
        _, commands, rows = self.render({}, config_db, confvar=dict(CONFVAR, API_VERSION=2))
        self.assertEqual(commands['psud'].split()[0], 'python2')
        self.assertEqual(rows['psud'], state('python', 'config_db', reason='python2_platform_api', read=RUST))
        self.assertEqual(commands['ycabled'], RUST_YCABLED)
        self.assertEqual(rows['ycabled'], state('rust', 'config_db', read=RUST))

    def test_selection_wins_over_the_platform_keys(self):
        """For the daemons whose Rust choice the template takes from
        use_rust_<daemon> and platform_api_<daemon>, the keys it sees."""
        template = os.path.join(self.work, 'keys.j2')
        with open(template, 'w') as f:
            f.write('{{ use_rust_psud }} {{ platform_api_psud }}\n')
        control = {'use_rust_psud': True, 'platform_api_psud': 'native'}
        cases = [
            ({}, 'True native'),
            ({'implementation': 'python'}, 'False native'),
            ({'platform_api': 'pyo3'}, 'True pyo3'),
        ]
        for row, keys in cases:
            with self.subTest(row=row):
                rows = {'psud': row} if row else {}
                decisions, _ = resolve(rows, control)
                output = self.cfggen(self.write('control.json', control),
                                     self.write('selection.json', pds.template_keys(decisions, rows)),
                                     self.write('config_db.json', {'PMON_DAEMON': rows}), template=template)
                self.assertEqual(output.strip(), keys)

    def test_template_runs_the_selection(self):
        """Every daemon, rendered by the real template, with the platform opting
        it into Rust (over native, where it has a platform API) and CONFIG_DB
        overriding each field."""
        # chassisd runs on a modular chassis, ycabled on a DualToR.
        confvar = dict(CONFVAR, IS_MODULAR_CHASSIS=1)
        for daemon in pds.DAEMONS:
            api = daemon in pds.PLATFORM_API_DAEMONS
            control = dict({'use_rust_' + daemon: True}, **({'platform_api_' + daemon: 'native'} if api else {}))
            # CONFIG_DB entry -> what runs, over which platform API
            cases = [({}, 'rust', 'native' if api else ''), (PYTHON, 'python', '')]
            if api:
                cases.append(({'platform_api': 'pyo3'}, 'rust', 'pyo3'))
            for row, implementation, platform_api in cases:
                with self.subTest(daemon=daemon, row=row):
                    config_db = dict(DUALTOR, PMON_DAEMON={daemon: row} if row else {})
                    _, commands, rows = self.render(control, config_db, confvar=confvar)
                    command = commands[daemon].split()
                    if implementation == 'rust' and daemon not in TEMPLATE_RUST_DAEMONS:
                        # The template has no Rust choice for it yet, and pmon says so.
                        self.assertNotIn('/usr/bin/' + daemon, command)
                        self.assertEqual(rows[daemon]['reason'], 'not_supported')
                    elif implementation == 'rust':
                        self.assertIn('/usr/bin/' + daemon, command)
                        if platform_api:
                            self.assertEqual(command[command.index('--platform-api') + 1], platform_api)
                        else:
                            self.assertNotIn('--platform-api', command)
                    else:
                        self.assertNotIn('/usr/bin/' + daemon, command)
                        self.assertIn('/usr/local/bin/' + daemon, command)
                        self.assertEqual((rows[daemon]['implementation'], rows[daemon]['platform_api']),
                                         ('python', ''))

    def test_docker_init_reads_the_selection_after_the_platform_file(self):
        script = self.cfggen(template=os.path.join(PMON_DIR, 'docker_init.j2'), data={'CONFIGURED_PLATFORM': 'vs'})
        renders = re.findall(r'^\s*sonic-cfggen (.*) -t \$SUPERVISOR_CONF_TEMPLATE', script, flags=re.M)
        self.assertEqual(renders, [
            '-d --redis-unix-socket -j $PMON_DAEMON_CONTROL_FILE $SELECTION_ARGS -a "$confvar"',
            '-d --redis-unix-socket $SELECTION_ARGS -a "$confvar"'])
        steps = ['rm -f $PMON_DAEMON_SELECTION',
                 '$PMON_DAEMON_SELECT select --control-file $PMON_DAEMON_CONTROL_FILE',
                 'SELECTION_ARGS="-j $PMON_DAEMON_SELECTION"',
                 'sonic-cfggen -d --redis-unix-socket -j $PMON_DAEMON_CONTROL_FILE',
                 '$PMON_DAEMON_SELECT report $REPORT_ARGS',
                 'exec /usr/local/bin/supervisord']
        positions = [script.find(step) for step in steps]
        self.assertNotIn(-1, positions, steps)
        self.assertEqual(positions, sorted(positions))

    def stand_in(self, name, commands):
        """A command that docker_init finds in place of pmon's."""
        path = os.path.join(self.work, 'bin', name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write('#!/bin/sh\n' + textwrap.dedent(commands))
        os.chmod(path, 0o755)

    def start_pmon(self, control, select_status, report, deadline):
        """Run docker_init from the selection to supervisord, in bash, with
        this tree's sonic-cfggen. The stand-in for pmon_daemon_select.py
        selects the Rust ycabled and exits with select_status, and runs the
        shell commands in `report` as its report. Returns the output, the
        arguments of its calls, and supervisord.conf's {program: command}."""
        calls, conf, selection = (os.path.join(self.work, name)
                                  for name in ('calls', 'supervisord.conf', 'selection.json'))
        control_file = os.path.join(self.work, 'missing.json')
        if control is not None:
            control_file = self.write('control.json', control)
        cfggen = [shutil.which(self.script[0]), '-c', CFGGEN_FROM_DB,
                  os.path.join(TEST_DIR, '..', 'sonic-cfggen'), self.write('config_db.json', DUALTOR)]
        self.stand_in('sonic-cfggen', 'exec {} "$@"'.format(' '.join(shlex.quote(arg) for arg in cfggen)))
        self.stand_in('supervisord', 'echo supervisord started')
        self.stand_in('python3', """
            shift   # /usr/bin/pmon_daemon_select.py
            echo "$@" >> {calls}
            case $1 in
            select) echo '{{"use_rust_ycabled": true}}' > {selection}; exit {select_status} ;;
            report) {report} ;;
            esac
            """.format(calls=calls, selection=selection, select_status=select_status, report=report))

        script = self.cfggen(template=os.path.join(PMON_DIR, 'docker_init.j2'), data={'CONFIGURED_PLATFORM': 'vs'})
        script = script[script.index('PMON_DAEMON_SELECT='):]
        for text, replacement in (('/etc/supervisor/pmon_daemon_select.json', selection),
                                  ('/usr/local/bin/supervisord', 'supervisord'),
                                  ('REPORT_DEADLINE=30', 'REPORT_DEADLINE={}'.format(deadline))):
            self.assertEqual(script.count(text), 1, text)
            script = script.replace(text, replacement)
        env = dict(os.environ, PATH=os.path.join(self.work, 'bin') + os.pathsep + os.environ['PATH'],
                   PMON_DAEMON_CONTROL_FILE=control_file, SUPERVISOR_CONF_TEMPLATE=TEMPLATE,
                   SUPERVISOR_CONF_FILE=conf, confvar=json.dumps(CONFVAR),
                   PLATFORM='x86_64-kvm_x86_64-r0')     # as docker_image_ctl sets it for pmon
        output = subprocess.run(['bash', '-c', script], env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT).stdout.decode()
        with open(calls) as f:
            arguments = [line.split() for line in f]
        os.remove(calls)
        with open(conf) as f:
            return output, arguments, pds.rendered_commands(f.read())

    def test_supervisord_starts_whatever_report_does(self):
        """A report that does not return, as when Redis stops replying once
        supervisord.conf is rendered, does not stop pmon starting. The cases
        take both renders of docker_init, with and without
        pmon_daemon_control.json, and both reports, with and without a
        selection."""
        conf = ['--supervisord-conf', os.path.join(self.work, 'supervisord.conf')]
        selection = ['--selection', os.path.join(self.work, 'selection.json')]
        platform_python = {'use_rust_ycabled': False}
        cases = [
            # control, select's status, report, its deadline, its arguments, ycabled's command
            (platform_python, 0, 'sleep 60; echo report returned', 3, selection + conf, RUST_YCABLED),
            (None, 1, 'trap "" TERM; sleep 60; echo report returned', 3, conf, PYTHON_YCABLED),
            (None, 0, 'echo report returned; exit 1', 30, selection + conf, RUST_YCABLED),
        ]
        for control, select_status, report, deadline, arguments, ycabled in cases:
            with self.subTest(control=control, select_status=select_status, report=report):
                output, calls, commands = self.start_pmon(control, select_status, report, deadline)
                self.assertEqual([call[0] for call in calls], ['select', 'report'], output)
                self.assertEqual(calls[1][1:], arguments)
                self.assertEqual(commands.get('ycabled'), ycabled, output)
                stopped = deadline < 30
                self.assertEqual('report did not finish in' in output, stopped, output)
                self.assertEqual('report returned' in output, not stopped, output)
                self.assertEqual(output.splitlines()[-1], 'supervisord started', output)

    def test_select_and_report(self):
        """The script as docker_init runs it, with stormond's Rust binary missing."""
        control = self.write('control.json', {})
        config_db = self.write('config_db.json', dict(DUALTOR, PMON_DAEMON={
            'chassisd': {'implementation': 'rust'},
            'psud': {'implementation': 'python'},
            'stormond': {'implementation': 'rust'},
            'xcvrd': {'implementation': 'rust'},
            'ycabled': {'implementation': 'rust'},
        }))
        selection = os.path.join(self.work, 'selection.json')
        conf = os.path.join(self.work, 'supervisord.conf')
        with mock.patch.object(pds.os, 'access', lambda path, mode: not path.endswith('/stormond')), \
                mock.patch.object(pds.syslog, 'syslog'), \
                mock.patch('sys.stderr', new_callable=io.StringIO) as stderr:
            self.assertEqual(pds.main(['select', '--control-file', control,
                                       '--config-db-json', config_db, '--output', selection]), 0)
        self.assertIn('PMON_DAEMON|xcvrd', stderr.getvalue())
        with open(conf, 'w') as f:
            f.write(self.cfggen(control, selection, config_db))
        with mock.patch('sys.stdout', new_callable=io.StringIO) as stdout:
            self.assertEqual(pds.main(['report', '--selection', selection, '--supervisord-conf', conf, '--print']), 0)
        self.assertEqual(json.loads(stdout.getvalue()), {
            # chassisd runs only on a modular chassis or a smart switch.
            'chassisd': state('', 'config_db', reason='not_running', read=RUST),
            'pcied': state('python', 'default'),
            'psud': state('python', 'config_db', read=PYTHON),
            'stormond': state('python', 'config_db', reason='rust_not_installed', read=RUST),
            'syseepromd': state('python', 'default'),
            'thermalctld': state('python', 'default'),
            'xcvrd': state('', 'config_db', reason='not_switchable', read=RUST),
            'ycabled': state('rust', 'config_db', read=RUST),
        })

    def test_select_failure_after_a_start(self):
        """A start that applied PMON_DAEMON, then one whose select failed:
        docker_init renders with the platform's choice alone, and report
        records what that runs in place of the previous start's rows."""
        control = self.write('control.json', {})
        config_db = self.write('config_db.json', dict(DUALTOR, PMON_DAEMON={'ycabled': RUST, 'xcvrd': RUST}))
        selection = os.path.join(self.work, 'selection.json')
        conf = os.path.join(self.work, 'supervisord.conf')

        def report(*selection_args):
            with mock.patch('sys.stdout', new_callable=io.StringIO) as stdout, \
                    mock.patch.object(pds.syslog, 'syslog'), mock.patch('sys.stderr', new_callable=io.StringIO):
                self.assertEqual(pds.main(['report', '--supervisord-conf', conf, '--print'] + list(selection_args)), 0)
            return json.loads(stdout.getvalue())

        with mock.patch.object(pds.os, 'access', lambda path, mode: True), mock.patch.object(pds.syslog, 'syslog'), \
                mock.patch('sys.stderr', new_callable=io.StringIO):
            self.assertEqual(pds.main(['select', '--control-file', control, '--config-db-json', config_db,
                                       '--output', selection]), 0)
        with open(conf, 'w') as f:
            f.write(self.cfggen(control, selection, config_db))
        rows = report('--selection', selection)
        self.assertEqual((rows['ycabled'], rows['xcvrd']['reason']),
                         (state('rust', 'config_db', read=RUST), 'not_switchable'))
        with open(conf, 'w') as f:
            f.write(self.cfggen(control, config_db))
        rows = report()
        self.assertEqual(rows, {daemon: state('python', '', reason='select_failed')
                                for daemon in ('pcied', 'psud', 'stormond', 'syseepromd', 'thermalctld', 'ycabled')})

    def test_state_db_rows_are_replaced(self):
        written = {'ycabled': state('rust', 'config_db', read=RUST)}
        table = mock.MagicMock()
        table.getKeys.return_value = ['ycabled', 'xcvrd']
        swsscommon = mock.MagicMock()
        swsscommon.Table.return_value = table
        swsscommon.FieldValuePairs = list
        with mock.patch.dict('sys.modules', {'swsscommon': mock.MagicMock(swsscommon=swsscommon),
                                             'swsscommon.swsscommon': swsscommon}):
            pds.write_state_db(written)
        # The Unix socket (no TCP), the default namespace, and writer authentication.
        swsscommon.DBConnector.assert_called_once_with('STATE_DB', 0, False, '', True)
        swsscommon.Table.assert_called_once_with(swsscommon.DBConnector.return_value, 'PMON_DAEMON_TABLE')
        table._del.assert_called_once_with('xcvrd')
        table.set.assert_called_once_with('ycabled', list(written['ycabled'].items()))

    def test_config_db_is_read_over_the_unix_socket(self):
        swsscommon = mock.MagicMock()
        connector = swsscommon.ConfigDBConnector.return_value
        with mock.patch.dict('sys.modules', {'swsscommon': mock.MagicMock(swsscommon=swsscommon),
                                             'swsscommon.swsscommon': swsscommon}):
            self.assertIs(pds.read_config_db(None), connector.get_table.return_value)
        swsscommon.ConfigDBConnector.assert_called_once_with(use_unix_socket_path=True)
        connector.get_table.assert_called_once_with('PMON_DAEMON')

    def test_unreadable_config_db_keeps_the_platform_choice(self):
        control = self.write('control.json', {'use_rust_ycabled': True})
        selection = os.path.join(self.work, 'selection.json')
        with mock.patch.object(pds.os, 'access', lambda path, mode: True), \
                mock.patch.object(pds.syslog, 'syslog'), \
                mock.patch('sys.stderr', new_callable=io.StringIO) as stderr:
            self.assertEqual(pds.main(['select', '--control-file', control, '--output', selection,
                                       '--config-db-json', os.path.join(self.work, 'missing.json')]), 0)
        self.assertIn('cannot read PMON_DAEMON', stderr.getvalue())
        with open(selection) as f:
            self.assertIs(json.load(f)['use_rust_ycabled'], True)

    def test_select_failure_is_an_error(self):
        """docker_init then renders without the selection."""
        with mock.patch.object(pds.syslog, 'syslog') as syslog, mock.patch('sys.stderr', new_callable=io.StringIO):
            self.assertEqual(pds.main(['select', '--config-db-json', self.write('config_db.json', {}),
                                       '--output', os.path.join(self.work, 'missing', 'selection.json')]), 1)
        self.assertEqual(syslog.call_args[0][0], pds.syslog.LOG_ERR)
