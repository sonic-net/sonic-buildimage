import os

import setuptools

# Runtime dependencies, one per line; BUILD.bazel reads the same file
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'install-requirements.txt')) as f:
    lines = [line.strip() for line in f]
dependencies = [d for d in lines if d and not d.startswith('#')]

setuptools.setup(
    name = 'sonic-bgpcfgd',
    version = '1.0',
    description = 'Utility to dynamically generate BGP configuration for FRR',
    author = 'Pavel Shirshov',
    author_email = 'pavelsh@microsoft.com',
    url = 'https://github.com/Azure/sonic-buildimage',
    packages = setuptools.find_packages(),
    entry_points = {
        'console_scripts': [
            'bgpcfgd = bgpcfgd.main:main',
            'staticroutebfd = staticroutebfd.main:main',
            'bgpmon = bgpmon.bgpmon:main',
            'bfdmon = bfdmon.bfdmon:main',
        ]
    },
    install_requires = dependencies,
    setup_requires = [
        'pytest-runner',
        'wheel'
    ],
    tests_require = [
        'pytest',
        'pytest-cov',
        'sonic-config-engine'
    ]
)
