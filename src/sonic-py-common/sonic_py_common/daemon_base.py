import logging
import signal
import sys
import syslog

from . import device_info
from .general import load_module_from_source
from .logger import Logger
from .syslogger import SysLogger

#
# Constants ====================================================================
#

REDIS_TIMEOUT_MSECS = 0

EEPROM_MODULE_NAME = 'eeprom'
EEPROM_CLASS_NAME = 'board'

# The empty namespace refers to linux host namespace.
EMPTY_NAMESPACE = ''

#
# Helper functions =============================================================
#

def db_connect(db_name, namespace=EMPTY_NAMESPACE, use_tcp=True, authenticate=False):
    from swsscommon import swsscommon
    if authenticate:
        return swsscommon.DBConnector(db_name, REDIS_TIMEOUT_MSECS, use_tcp, namespace, True)
    return swsscommon.DBConnector(db_name, REDIS_TIMEOUT_MSECS, use_tcp, namespace)


def db_connect_remote(db_id, host, port=6379):
    """
    Connect to a Redis instance on a remote host by IP and port,
    bypassing database_config.json lookup entirely.

    Args:
        db_id: Redis database index (e.g. 6 for STATE_DB, 4 for CONFIG_DB)
        host : IP address of the remote Redis
        port : TCP port of the remote Redis (default 6379)

    Returns:
        A swsscommon.DBConnector connected to the remote instance.
    """
    from swsscommon import swsscommon
    return swsscommon.DBConnector(db_id, host, port, REDIS_TIMEOUT_MSECS)


#
# DaemonBase ===================================================================
#


class DaemonBase(Logger):
    def __init__(self, log_identifier, use_syslogger=True, enable_runtime_log_config=False):
        super().__init__()
        if use_syslogger:
            self.logger_instance = SysLogger(log_identifier, enable_runtime_config=enable_runtime_log_config)
        else:
            self.logger_instance = Logger(
                log_identifier=log_identifier,
                log_facility=Logger.LOG_FACILITY_DAEMON,
                log_option=(Logger.LOG_OPTION_NDELAY | Logger.LOG_OPTION_PID)
            )

        # Register our default signal handlers, unless the signal already has a
        # handler registered, most likely from a subclass implementation
        if not signal.getsignal(signal.SIGHUP):
            signal.signal(signal.SIGHUP, self.signal_handler)
        if not signal.getsignal(signal.SIGINT):
            signal.signal(signal.SIGINT, self.signal_handler)
        if not signal.getsignal(signal.SIGTERM):
            signal.signal(signal.SIGTERM, self.signal_handler)

    def log(self, priority, message, also_print_to_console=False):
        self.logger_instance.log(priority, message, also_print_to_console)

    def log_error(self, message, also_print_to_console=False):
        self.logger_instance.log_error(message, also_print_to_console)

    def log_warning(self, message, also_print_to_console=False):
        self.logger_instance.log_warning(message, also_print_to_console)

    def log_notice(self, message, also_print_to_console=False):
        self.logger_instance.log_notice(message, also_print_to_console)

    def log_info(self, message, also_print_to_console=False):
        self.logger_instance.log_info(message, also_print_to_console)

    def log_debug(self, message, also_print_to_console=False):
        self.logger_instance.log_debug(message, also_print_to_console)

    
    # Default signal handler; can be overridden by subclass
    def signal_handler(self, sig, frame):
        if sig == signal.SIGHUP:
            self.log_info("DaemonBase: Caught SIGHUP - ignoring...")
        elif sig == signal.SIGINT:
            self.log_info("DaemonBase: Caught SIGINT - exiting...")
            sys.exit(128 + sig)
        elif sig == signal.SIGTERM:
            self.log_info("DaemonBase: Caught SIGTERM - exiting...")
            sys.exit(128 + sig)
        else:
            self.log_warning("DaemonBase: Caught unhandled signal '{}'".format(sig))

    # Loads platform specific platform module from source
    def load_platform_util(self, module_name, class_name, *, use_tcp=True):
        platform_util = None

        # Resolve the platform path and populate the HWSKU cache for platform plugins.
        platform_path, _ = device_info.get_paths_to_platform_and_hwsku_dirs(use_tcp=use_tcp)

        try:
            module_file = "/".join([platform_path, "plugins", module_name + ".py"])
            module = load_module_from_source(module_name, module_file)
        except IOError as e:
            raise IOError("Failed to load platform module '%s': %s" % (module_name, str(e)))

        try:
            platform_util_class = getattr(module, class_name)
            # board class of eeprom requires 4 paramerters, need special treatment here.
            if module_name == EEPROM_MODULE_NAME and class_name == EEPROM_CLASS_NAME:
                platform_util = platform_util_class('','','','')
            else:
                platform_util = platform_util_class()
        except AttributeError as e:
            raise AttributeError("Failed to instantiate '%s' class: %s" % (class_name, str(e)))

        return platform_util

    # Runs daemon
    def run(self):
        raise NotImplementedError()
