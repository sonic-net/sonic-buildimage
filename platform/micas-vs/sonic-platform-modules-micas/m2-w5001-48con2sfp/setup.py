from setuptools import setup

setup(
    name="sonic-platform",
    version="1.0",
    description="SONiC platform API implementation for M2-W5001-48CON2SFP",
    license="Apache 2.0",
    author="SONiC Team",
    author_email="support",
    maintainer="support",
    packages=[
        "sonic_platform",
        "plat_hal",
        "wbutil",
        "eepromutil",
        "restful_util",
        "hal-config",
        "config",
    ],
    py_modules=[
        "hal_pltfm",
        "platform_util",
        "platform_intf",
    ],
    classifiers=[
        "Development Status :: 3 - Alpha",
        "Environment :: Plugins",
        "Intended Audience :: Developers",
        "Operating System :: POSIX :: Linux",
        "Programming Language :: Python :: 3.7",
        "Topic :: Utilities",
    ],
    keywords="sonic SONiC platform PLATFORM",
)
