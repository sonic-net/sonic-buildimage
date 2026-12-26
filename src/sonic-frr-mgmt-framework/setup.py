import os

import setuptools

# Runtime dependencies, one per line; BUILD.bazel reads the same file
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'install-requirements.txt')) as f:
    lines = [line.strip() for line in f]
dependencies = [d for d in lines if d and not d.startswith('#')]

setuptools.setup(
    name = 'sonic-frr-mgmt-framework',
    version = '1.0',
    description = 'Utility to dynamically configuration FRR based on config DB data update event',
    url = 'https://github.com/Azure/sonic-buildimage',
    packages = setuptools.find_packages(),
    entry_points = {
        'console_scripts': [
            'frrcfgd = frrcfgd.frrcfgd:main',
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
    ],
    data_files = [('sonic/frrcfgd', ['templates/bgpd/bgpd.conf.j2',
                                     'templates/bgpd/bgpd.conf.db.j2',
                                     'templates/bgpd/bgpd.conf.db.route_map.j2',
                                     'templates/bgpd/bgpd.conf.db.pref_list.j2',
                                     'templates/bgpd/bgpd.conf.db.nbr_or_peer.j2',
                                     'templates/bgpd/bgpd.conf.db.nbr_af.j2',
                                     'templates/bgpd/bgpd.conf.db.comm_list.j2',
                                     'templates/bgpd/bgpd.conf.db.addr_family.j2',
                                     'templates/bgpd/bgpd.conf.db.addr_family.evpn.j2',
                                     'templates/bfdd/bfdd.conf.j2',
                                     'templates/ospfd/ospfd.conf.j2',
                                     'templates/ospfd/ospfd.conf.db.area.j2',
                                     'templates/ospfd/ospfd.conf.db.comm_list.j2',
                                     'templates/ospfd/ospfd.conf.db.distributeroute.j2',
                                     'templates/ospfd/ospfd.conf.db.interface.j2',
                                     'templates/ospfd/ospfd.conf.db.policyrange.j2',
                                     'templates/ospfd/ospfd.conf.db.vlink.j2',
                                     'templates/staticd/staticd.conf.j2',
                                     'templates/staticd/staticd.db.conf.j2',
                                     'templates/staticd/staticd.db.default_route.conf.j2',
                                     'templates/frr/frr.conf.j2',
                                     'templates/frr/frr.conf.evpn_mh.j2'])
    ]
)
