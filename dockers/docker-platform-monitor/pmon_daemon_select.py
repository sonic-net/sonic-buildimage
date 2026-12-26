#!/usr/bin/env python3
"""Choose the Python or Rust implementation of each pmon daemon.

docker_init runs this around the render of supervisord.conf:

  select  reads CONFIG_DB PMON_DAEMON and the platform's
          pmon_daemon_control.json, and writes the template's use_rust_<daemon>
          and platform_api_<daemon> keys for every daemon it can switch.
          docker_init passes the file to sonic-cfggen after
          pmon_daemon_control.json, so a CONFIG_DB choice wins over the
          platform's.
  report  reads the rendered supervisord.conf back and records in STATE_DB
          PMON_DAEMON_TABLE what each daemon will run, why a daemon does not
          run what was asked for, and the PMON_DAEMON fields pmon read.
          Without a selection, after a failed `select`, it records what
          supervisord.conf runs, with the reason select_failed.

Each field of PMON_DAEMON|<daemon> overrides the platform's key on its own: an
absent field keeps the platform's choice, and without one the Python daemon
over pyo3.  CONFIG_DB cannot start a daemon the platform does not run, and a
daemon whose Rust binary is not installed runs in Python.

Neither step may stop pmon starting: a bad CONFIG_DB value is logged and
ignored, docker_init renders without the selection if `select` fails, and it
stops `report` at a deadline.
"""

import argparse
import json
import os
import re
import sys
import syslog

# The daemons whose supervisord program the template can run in either language.
DAEMONS = ('chassisd', 'pcied', 'psud', 'stormond', 'syseepromd', 'thermalctld', 'ycabled')
# The Rust ycabled takes no --platform-api: it has no platform API to choose.
PLATFORM_API_DAEMONS = frozenset(DAEMONS) - {'ycabled'}
IMPLEMENTATIONS = ('python', 'rust')
PLATFORM_APIS = ('pyo3', 'native')
RUST_BINARY = '/usr/bin/{}'

TABLE = 'PMON_DAEMON'
STATE_TABLE = 'PMON_DAEMON_TABLE'
# The selection file carries the decisions to `report` under this key, which
# the template does not read.
SELECTION_KEY = 'pmon_daemon_select'
SYSLOG_IDENTIFIER = 'pmon_daemon_select'


def log(priority, message):
    syslog.syslog(priority, message)
    # docker_init runs before pmon's rsyslogd starts, so syslog gets the message
    # only when this runs by hand: print it to the container log as well.
    print(message, file=sys.stderr)


def log_warning(message):
    log(syslog.LOG_WARNING, message)


def _configured(row, field, allowed, daemon, warn):
    value = row.get(field)
    if value is None:
        return None
    if value not in allowed:
        warn('{}|{}: ignoring {}={!r}, not one of {}'.format(TABLE, daemon, field, value, ', '.join(allowed)))
        return None
    return value


def resolve(rows, control, rust_installed, warn=log_warning):
    """Return {daemon: decision} for every daemon in DAEMONS.

    rows: CONFIG_DB PMON_DAEMON, {daemon: {field: value}}.
    control: the pmon_daemon_control.json docker_init chose, {} if none.
    rust_installed: callable(daemon), whether the daemon's Rust binary is installed.
    """
    for name in sorted(set(rows) - set(DAEMONS)):
        warn('{}|{}: pmon cannot switch this daemon; ignoring it'.format(TABLE, name))
    decisions = {}
    for daemon in DAEMONS:
        row = rows.get(daemon) or {}
        implementation = _configured(row, 'implementation', IMPLEMENTATIONS, daemon, warn)
        if implementation is not None:
            source = 'config_db'
        elif 'use_rust_' + daemon in control:
            # The template's own test of the key: any true value.
            implementation = 'rust' if control['use_rust_' + daemon] else 'python'
            source = 'platform'
        else:
            implementation, source = 'python', 'default'
        reason = ''
        if implementation == 'rust' and not rust_installed(daemon):
            implementation, reason = 'python', 'rust_not_installed'
        platform_api = ''
        if daemon in PLATFORM_API_DAEMONS:
            platform_api = (_configured(row, 'platform_api', PLATFORM_APIS, daemon, warn)
                            or control.get('platform_api_' + daemon) or 'pyo3')
        elif 'platform_api' in row:
            warn('{}|{}: ignoring platform_api, the daemon has no platform API to choose'.format(TABLE, daemon))
        decisions[daemon] = {
            'implementation': implementation,
            'platform_api': platform_api,
            'source': source,
            'reason': reason,
        }
    return decisions


def consumed(rows):
    """The PMON_DAEMON fields as read, valid or not, per daemon: `report`
    records them so that a reader can tell whether CONFIG_DB has changed since."""
    return {name: {field: str((row or {}).get(field, '')) for field in ('implementation', 'platform_api')}
            for name, row in rows.items()}


def template_keys(decisions, configured):
    """The pmon_daemon_control.json keys that carry the decisions, and what
    `report` needs: the decisions and the PMON_DAEMON fields they came from."""
    keys = {}
    for daemon, decision in decisions.items():
        keys['use_rust_' + daemon] = decision['implementation'] == 'rust'
        if decision['platform_api']:
            keys['platform_api_' + daemon] = decision['platform_api']
    keys[SELECTION_KEY] = {'decisions': decisions, 'configured': consumed(configured)}
    return keys


def rendered_commands(conf):
    """{program: command} from a supervisord.conf."""
    commands, program = {}, None
    for line in conf.splitlines():
        # A command= line can be indented by the template's option blocks.
        line = line.strip()
        if line.startswith('['):
            match = re.match(r'\[program:([^\]]+)\]$', line)
            program = match.group(1) if match else None
        elif program and line.startswith('command='):
            commands[program] = line[len('command='):]
    return commands


def runs(daemon, command):
    """(implementation, platform_api) of a daemon's supervisord command."""
    if not re.search(r'(^|[\s"]){}(\s|"|$)'.format(re.escape(RUST_BINARY.format(daemon))), command):
        return 'python', ''
    platform_api = re.search(r'--platform-api (\S+)', command)
    return 'rust', platform_api.group(1) if platform_api else ''


def runs_python2(command):
    """Whether a supervisord command runs Python 2, as the template does for
    some daemons on a Python 2 platform API, whatever use_rust_<daemon> says."""
    return re.search(r'(^|[\s"/])python2(\.\d+)?(\s|"|$)', command) is not None


def state_rows(decisions, commands, configured):
    """STATE_DB rows: one per daemon in DAEMONS that supervisord.conf runs, and
    one per daemon CONFIG_DB names that it does not run, because the platform
    does not run it (not_running) or pmon cannot switch it (not_switchable).
    Each row also holds the PMON_DAEMON fields pmon read (config_db_*).
    Without decisions (select failed), the rows record only what runs."""
    if decisions is None:
        decisions = {daemon: {'implementation': None, 'source': '', 'reason': 'select_failed'}
                     for daemon in DAEMONS}
        configured = {}
    rows = {}
    for daemon, decision in decisions.items():
        command = commands.get(daemon)
        if command is None:
            continue
        implementation, platform_api = runs(daemon, command)
        reason = decision['reason']
        if decision['implementation'] == 'rust' and implementation != 'rust':
            reason = 'python2_platform_api' if runs_python2(command) else 'not_supported'
        rows[daemon] = {
            'implementation': implementation,
            'platform_api': platform_api,
            'source': decision['source'],
            'reason': reason,
        }
    for name in configured:
        if name not in rows:
            rows[name] = {
                'implementation': '',
                'platform_api': '',
                'source': 'config_db',
                'reason': 'not_running' if name in decisions else 'not_switchable',
            }
    for name, row in rows.items():
        read = configured.get(name, {})
        row['config_db_implementation'] = read.get('implementation', '')
        row['config_db_platform_api'] = read.get('platform_api', '')
    return rows


def read_config_db(path):
    if path:
        with open(path) as f:
            return json.load(f).get(TABLE, {})
    from swsscommon.swsscommon import ConfigDBConnector
    # Redis has no TCP port when it is protected.
    config_db = ConfigDBConnector(use_unix_socket_path=True)
    config_db.connect()
    return config_db.get_table(TABLE)


def write_state_db(rows):
    from swsscommon.swsscommon import DBConnector, FieldValuePairs, Table
    # Over the Unix socket, not TCP (False), in the default namespace, as an
    # authenticated writer (True): a protected Redis refuses other writes, and
    # an unprotected one ignores the authentication.
    table = Table(DBConnector('STATE_DB', 0, False, '', True), STATE_TABLE)
    for key in table.getKeys():
        if key not in rows:
            table._del(key)
    for daemon, fields in rows.items():
        # Every row has the same fields, so this replaces the previous one.
        table.set(daemon, FieldValuePairs(list(fields.items())))


def log_rows(rows):
    for daemon, row in sorted(rows.items()):
        what = ' over '.join(filter(None, (row['implementation'], row['platform_api'])))
        if row['reason'] == 'select_failed':
            log_warning('{} runs {}: {} was not applied'.format(daemon, what, TABLE))
        elif row['reason'] == 'not_running':
            log(syslog.LOG_NOTICE, '{}|{}: the platform does not run this daemon'.format(TABLE, daemon))
        elif row['reason'] and row['reason'] != 'not_switchable':
            log_warning('{} runs {}, not rust: {}'.format(daemon, what, row['reason']))
        elif row['source'] == 'config_db' and what:
            log(syslog.LOG_NOTICE, '{} runs {}, as {} chooses'.format(daemon, what, TABLE))


def select(args):
    control = {}
    if args.control_file and os.path.exists(args.control_file):
        with open(args.control_file) as f:
            control = json.load(f)
    try:
        rows = read_config_db(args.config_db_json)
    except Exception as e:
        log_warning('cannot read {}, keeping the platform choice: {}'.format(TABLE, e))
        rows = {}
    decisions = resolve(rows, control, lambda d: os.access(RUST_BINARY.format(d), os.X_OK))
    with open(args.output, 'w') as f:
        json.dump(template_keys(decisions, rows), f, indent=4, sort_keys=True)


def report(args):
    selection = {'decisions': None, 'configured': {}}
    if args.selection:
        with open(args.selection) as f:
            selection = json.load(f)[SELECTION_KEY]
    with open(args.supervisord_conf) as f:
        rows = state_rows(selection['decisions'], rendered_commands(f.read()), selection['configured'])
    if args.print:
        print(json.dumps(rows, indent=4, sort_keys=True))
        return
    log_rows(rows)
    write_state_db(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    select_parser = commands.add_parser('select', help='write the template keys for sonic-cfggen -j')
    select_parser.add_argument('--control-file', help="the platform's pmon_daemon_control.json, if any")
    select_parser.add_argument('--config-db-json', help='read PMON_DAEMON from this file instead of CONFIG_DB')
    select_parser.add_argument('--output', required=True)
    select_parser.set_defaults(run=select)
    report_parser = commands.add_parser('report', help='record what supervisord.conf runs in STATE_DB')
    report_parser.add_argument('--selection', help='the file `select` wrote; without it, select failed')
    report_parser.add_argument('--supervisord-conf', required=True)
    report_parser.add_argument('--print', action='store_true', help='print the rows instead of writing STATE_DB')
    report_parser.set_defaults(run=report)
    args = parser.parse_args(argv)

    syslog.openlog(SYSLOG_IDENTIFIER)
    try:
        args.run(args)
    except Exception as e:
        log(syslog.LOG_ERR, '{} failed: {!r}'.format(args.command, e))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
