# SONiC P4RT package

SONIC_P4RT_VERSION = 0.0.1

SONIC_P4RT = sonic-p4rt_$(SONIC_P4RT_VERSION)_$(CONFIGURED_ARCH).deb
$(SONIC_P4RT)_SRC_PATH = $(SRC_PATH)/sonic-p4rt
# Bazel builds this package from the modules that sonic-pins pins in
# sonic-bazel-registry (sonic-swss-common, libnl3, libyang), not from native
# packages. So no native package is listed in _DEPENDS or _RDEPENDS: both are
# part of the DPKG cache key, and libswsscommon would add its own inputs and
# those of the YANG wheels to the key of a package they cannot change.
# _AFTER is not part of the key. It makes the build wait until
# libswsscommon-dev and its dependencies are installed: a broken libswsscommon
# or YANG wheel then fails the build before the hours-long Bazel build starts.
# P4RT loads the native libswsscommon at run time. Without _RDEPENDS, an image
# that lists this package has to bring libswsscommon itself, as
# rules/docker-p4rt.mk does. If the recipe ever reads a native package, list
# that package in _DEPENDS.
$(SONIC_P4RT)_AFTER += $(LIBSWSSCOMMON_DEV)-install
SONIC_MAKE_DEBS += $(SONIC_P4RT)

SONIC_P4RT_DBG = sonic-p4rt-dbgsym_$(SONIC_P4RT_VERSION)_$(CONFIGURED_ARCH).deb
$(SONIC_P4RT_DBG)_DEPENDS += $(SONIC_P4RT)
$(SONIC_P4RT_DBG)_RDEPENDS += $(SONIC_P4RT)
$(eval $(call add_derived_package,$(SONIC_P4RT),$(SONIC_P4RT_DBG)))

export SONIC_P4RT SONIC_P4RT_DBG SONIC_P4RT_VERSION

# The .c, .cpp, .h & .hpp files under src/{$DBG_SRC_ARCHIVE list}
# are archived into debug one image to facilitate debugging.
DBG_SRC_ARCHIVE += sonic-p4rt
