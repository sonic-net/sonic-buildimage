from __future__ import print_function
import glob
import os
import sys

from setuptools import setup
import pkg_resources
from packaging import version

# Runtime dependencies, one per line; BUILD.bazel reads the same file.
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'install-requirements.txt')) as f:
    lines = [line.strip() for line in f]
dependencies = [d for d in lines if d and not d.startswith('#')]

# sonic_dependencies, version requirement only supports '>='
sonic_dependencies = [d for d in dependencies if d.startswith('sonic-')]

# Common modules for python2 and python3
py_modules = [
    'config_samples',
    'minigraph',
    'minigraph_ext',
    'openconfig_acl',
    'portconfig',
    'smartswitch_config',
    'asic_sensors_config',
    'gearbox_sensors_config'
]
if os.path.isfile(os.path.join(os.path.dirname(__file__), 'minigraph_custom.py')):
    py_modules.append('minigraph_custom')

if sys.version_info.major == 3:
    # Python 3-only modules
    py_modules += [
        'sonic_yang_cfg_generator'
    ]

for package in sonic_dependencies:
    try:
        package_dist = pkg_resources.get_distribution(package.split(">=")[0])
    except pkg_resources.DistributionNotFound:
        print(package + " is not found!", file=sys.stderr)
        print("Please build and install SONiC python wheels dependencies from sonic-buildimage", file=sys.stderr)
        exit(1)
    if ">=" in package:
        if version.parse(package_dist.version) >= version.parse(package.split(">=")[1]):
            continue
        print(package + " version not match!", file=sys.stderr)
        exit(1)

setup(
    name = 'sonic-config-engine',
    version = '1.0',
    description = 'Utilities for generating SONiC configuration files',
    author = 'Taoyu Li',
    author_email = 'taoyl@microsoft.com',
    url = 'https://github.com/Azure/sonic-buildimage',
    py_modules = py_modules,
    scripts = [
        'sonic-cfggen',
    ],
    install_requires = dependencies,
    data_files = [
        ('/usr/share/sonic/templates', glob.glob('data/*')),
    ],
    setup_requires= [
        'pytest-runner',
        'wheel'
    ],
    tests_require=[
        'pytest',
    ],
    classifiers = [
        'Intended Audience :: Developers',
        'Natural Language :: English',
        'Programming Language :: Python :: 2',
        'Programming Language :: Python :: 2.7',
        'Programming Language :: Python :: 3',
        'Programming Language :: Python :: 3.5',
        'Programming Language :: Python :: 3.6',
        'Programming Language :: Python :: 3.7',
        'Programming Language :: Python :: 3.8',
    ],
    keywords = 'SONiC sonic-cfggen config-engine PYTHON python'
)
