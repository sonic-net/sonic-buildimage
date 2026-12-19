SEDUTIL_GITHUB_URL = https://github.com/ChubbyAnt/sedutil
SEDUTIL_VERSION = 1.15-5ad84d8
SEDUTIL = sedutil_$(SEDUTIL_VERSION)_$(CONFIGURED_ARCH).deb
$(SEDUTIL)_SRC_PATH = $(SRC_PATH)/sedutil
$(SEDUTIL)_BUILD_UMASK = 0022

# Pattern-specific exports lose this umask with GNU Make 4.4.1.
SEDUTIL_SAVED_DEFAULT_GOAL := $(.DEFAULT_GOAL)
$(DEBS_PATH)/$(SEDUTIL): private export SONIC_PACKAGE_BUILD_UMASK := $($(SEDUTIL)_BUILD_UMASK)
$(DEBS_PATH)/$(SEDUTIL): private SHELL := $(abspath scripts/package_build_shell/bash)
.DEFAULT_GOAL := $(SEDUTIL_SAVED_DEFAULT_GOAL)

SONIC_MAKE_DEBS += $(SEDUTIL)

export SEDUTIL_GITHUB_URL
export SEDUTIL_VERSION
export SEDUTIL
