import os

import setuptools

# Runtime dependencies, one per line; BUILD.bazel reads the same file
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'install-requirements.txt')) as f:
    dependencies = f.read().splitlines()

setuptools.setup(
    name = 'sonic-bmpcfgd-services',
    version = '1.0',
    description = 'Python services which run in the bmp container',
    license = 'Apache 2.0',
    author = 'SONiC Team',
    author_email = 'linuxnetdev@microsoft.com',
    url = 'https://github.com/Azure/sonic-buildimage',
    maintainer = 'Feng Pan',
    maintainer_email = 'fenpan@microsoft.com',
    packages=[
        'bmpcfgd',
        'tests'
    ],
    install_requires = dependencies,
    entry_points={
        'console_scripts': [
            'bmpcfgd = bmpcfgd.bmpcfgd:main',
        ]
    },
    setup_requires = [
        'pytest-runner',
        'wheel'
    ],
    tests_require = [
        'parameterized',
        'pytest',
        'pyfakefs',
        'sonic-py-common',
        'pytest-cov'
    ],
)
