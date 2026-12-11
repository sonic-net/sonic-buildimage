from __future__ import print_function
import os
import platform
import sys
from setuptools import setup
from setuptools.command.build_py import build_py
import pkg_resources


def target_architecture():
    architecture = os.environ.get('CONFIGURED_ARCH') or platform.machine()
    return 'armhf' if architecture.startswith(('armv6', 'armv7', 'armv8l')) else architecture


include_sonic_grpc = sys.version_info >= (3, 9) and target_architecture() != 'armhf'

extra_packages = []
build_dependencies = []
cmdclass = {}
license_files = None

if include_sonic_grpc:
    from generate_protos import GENERATOR_VERSION, generate

    class BuildPy(build_py):
        def run(self):
            generate()
            build_py.run(self)

    extra_packages = [
        'sonic_grpc',
        'sonic_grpc.gnoi',
    ]
    build_dependencies = [
        'grpcio-tools>={}'.format(GENERATOR_VERSION),
    ]
    cmdclass = {'build_py': BuildPy}
    license_files = ['proto/LICENSE']

# Runtime dependencies, one per line; BUILD.bazel reads the same file.
# grpcio and protobuf are needed only with sonic_grpc.
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'install-requirements.txt')) as f:
    lines = [line.strip() for line in f]
dependencies = [d for d in lines if d and not d.startswith('#')
                and (include_sonic_grpc or pkg_resources.Requirement.parse(d).project_name not in ('grpcio', 'protobuf'))]

# SONiC supplies these dependencies before building this wheel. Check them here
# so pip cannot resolve a missing or incompatible package from PyPI.
sonic_dependencies = [d for d in dependencies
                      if pkg_resources.Requirement.parse(d).project_name in ('redis-dump-load', 'grpcio', 'protobuf')]
for package in sonic_dependencies + build_dependencies:
    requirement = pkg_resources.Requirement.parse(package)
    try:
        package_dist = pkg_resources.get_distribution(requirement.project_name)
    except pkg_resources.DistributionNotFound:
        print(package + " is not found!", file=sys.stderr)
        print("Please build and install SONiC python wheels dependencies from sonic-buildimage", file=sys.stderr)
        exit(1)
    if package_dist.version not in requirement:
        print(package + " version not match!", file=sys.stderr)
        exit(1)

setup_args = dict(
    name='sonic-py-common',
    version='1.0',
    description='Common Python libraries for SONiC',
    license='Apache 2.0',
    author='SONiC Team',
    author_email='linuxnetdev@microsoft.com',
    url='https://github.com/Azure/SONiC',
    maintainer='Joe LeVeque',
    maintainer_email='jolevequ@microsoft.com',
    install_requires=dependencies,
    packages=[
        'sonic_py_common',
    ] + extra_packages,
    cmdclass=cmdclass,
    setup_requires= [
        'pytest-runner',
        'wheel',
    ],
    tests_require=[
        'pytest',
        'ijson',
        'mock==3.0.5' # For python 2. Version >=4.0.0 drops support for py2
    ],
    extras_require={
        'testing': ['pytest', 'ijson'],
    },
    entry_points={
        'console_scripts': [
            'sonic-db-load = sonic_py_common.sonic_db_dump_load:sonic_db_dump_load',
            'sonic-db-dump = sonic_py_common.sonic_db_dump_load:sonic_db_dump_load',
        ],
    },
    classifiers=[
        'Intended Audience :: Developers',
        'Operating System :: Linux',
        'Programming Language :: Python :: 2.7',
        'Programming Language :: Python :: 3.5',
        'Programming Language :: Python',
    ],
    keywords='SONiC sonic PYTHON python COMMON common',
    test_suite = 'setup.get_test_suite'
)

if license_files is not None:
    setup_args['license_files'] = license_files

setup(**setup_args)
