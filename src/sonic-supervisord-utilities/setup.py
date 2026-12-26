import os
from setuptools import setup
import sys
import pkg_resources
from packaging import version

# Runtime dependencies, one per line; BUILD.bazel reads the same file
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'install-requirements.txt')) as f:
    lines = [line.strip() for line in f]
dependencies = [d for d in lines if d and not d.startswith('#')]

# sonic_dependencies, version requirement only supports '>='
sonic_dependencies = [d for d in dependencies if d.startswith('sonic-')]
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
    name='sonic-supervisord-utilities',
    version='1.0',
    description='SONiC supervisord utilities',
    license='Apache 2.0',
    author='SONiC Team',
    author_email='linuxnetdev@microsoft.com',
    url='https://github.com/Azure/sonic-buildimage',
    install_requires=dependencies,
    packages=[
        # 'sonic_supervisord_utilities',
        # 'tests'
    ],
    scripts=[
        'scripts/supervisor-proc-exit-listener',
    ],
    setup_requires=[
    ],
    tests_require=[
        'pytest-runner',
        'pytest',
        'mock>=2.0.0'
    ],
    classifiers=[
        'Development Status :: 4 - Beta',
        'Environment :: No Input/Output (Daemon)',
        'Intended Audience :: Developers',
        'Intended Audience :: Information Technology',
        'Intended Audience :: System Administrators',
        'License :: OSI Approved :: Apache Software License',
        'Natural Language :: English',
        'Operating System :: POSIX :: Linux',
        'Programming Language :: Python :: 3.7',
        'Topic :: System :: Hardware',
    ],
    keywords='SONiC sonic',
    test_suite='setup.get_test_suite'
)
