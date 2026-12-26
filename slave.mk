###############################################################################
## Presettings
###############################################################################

# Select bash for commands
.ONESHELL:
SHELL = /bin/bash
.SHELLFLAGS += -e
USER = $(shell id -un)
UID = $(shell id -u)
GUID = $(shell id -g)

ifeq ($(SONIC_IMAGE_VERSION),)
	override SONIC_IMAGE_VERSION := $(shell export BUILD_TIMESTAMP=$(BUILD_TIMESTAMP) && export BUILD_NUMBER=$(BUILD_NUMBER) && . functions.sh && sonic_get_version)
endif

.SECONDEXPANSION:

NULL :=
SPACE := $(NULL) $(NULL)

###############################################################################
## General definitions
###############################################################################

SRC_PATH = src
RULES_PATH = rules
TARGET_PATH = target
DOCKERS_PATH = dockers
BLDENV := $(shell lsb_release -cs)
DEBS_PATH = $(TARGET_PATH)/debs/$(BLDENV)
FILES_PATH = $(TARGET_PATH)/files/$(BLDENV)
PHONY_PATH = $(TARGET_PATH)/phony/$(BLDENV)
PYTHON_DEBS_PATH = $(TARGET_PATH)/python-debs/$(BLDENV)
PYTHON_WHEELS_PATH = $(TARGET_PATH)/python-wheels/$(BLDENV)
PROJECT_ROOT := $(shell pwd)
BULLSEYE_DEBS_PATH = $(TARGET_PATH)/debs/bullseye
BULLSEYE_FILES_PATH = $(TARGET_PATH)/files/bullseye
BOOKWORM_DEBS_PATH = $(TARGET_PATH)/debs/bookworm
BOOKWORM_FILES_PATH = $(TARGET_PATH)/files/bookworm
BOOKWORM_PHONY_PATH = $(TARGET_PATH)/phony/bookworm
TRIXIE_DEBS_PATH = $(TARGET_PATH)/debs/trixie
TRIXIE_FILES_PATH = $(TARGET_PATH)/files/trixie
TRIXIE_PHONY_PATH = $(TARGET_PATH)/phony/trixie

DBG_IMAGE_MARK = dbg
DBG_SRC_ARCHIVE_FILE = $(TARGET_PATH)/sonic_src.tar.gz
SOURCE_ARCHIVE_PATH = $(TARGET_PATH)/sonic-buildimage-source
ENABLE_SOURCE_ARCHIVE ?= n
BUILD_WORKDIR = /sonic
DPKG_ADMINDIR_PATH = $(BUILD_WORKDIR)/dpkg
SLAVE_DIR ?= sonic-slave-$(BLDENV)

CONFIGURED_PLATFORM = $(if $(PLATFORM),$(PLATFORM),$(shell [ -f .platform ] && cat .platform || echo generic))
PLATFORM_PATH = platform/$(CONFIGURED_PLATFORM)
CONFIGURED_ARCH := $(shell [ -f .arch ] && cat .arch || echo amd64)
ifeq ($(PLATFORM_ARCH),)
	override PLATFORM_ARCH = $(CONFIGURED_ARCH)
endif
DOCKER_BASE_ARCH := $(CONFIGURED_ARCH)
ifeq ($(CONFIGURED_ARCH),armhf)
	override DOCKER_BASE_ARCH = arm32v7
	override DOCKER_DEFAULT_PLATFORM = linux/arm/v7
else
ifeq ($(CONFIGURED_ARCH),arm64)
	override DOCKER_BASE_ARCH = arm64v8
ifneq ($(filter y,$(MULTIARCH_QEMU_ENVIRON) $(CROSS_BUILD_ENVIRON)),)
	override DOCKER_DEFAULT_PLATFORM = linux/arm64
endif
endif
endif

IMAGE_DISTRO := trixie
IMAGE_DISTRO_DEBS_PATH = $(TARGET_PATH)/debs/$(IMAGE_DISTRO)
IMAGE_DISTRO_FILES_PATH = $(TARGET_PATH)/files/$(IMAGE_DISTRO)

# Python 2 packages will not be available in Bullseye and newer
ifneq ($(filter bullseye bookworm trixie,$(BLDENV)),)
ENABLE_PY2_MODULES = n
else
ENABLE_PY2_MODULES = y
endif

export BUILD_NUMBER
export BUILD_TIMESTAMP
export SONIC_IMAGE_VERSION
export CONFIGURED_PLATFORM
export CONFIGURED_ARCH
export TARGET_BOOTLOADER
export PYTHON_WHEELS_PATH
export IMAGE_DISTRO
export IMAGE_DISTRO_DEBS_PATH
export MULTIARCH_QEMU_ENVIRON
export DOCKER_BASE_ARCH
export DOCKER_DEFAULT_PLATFORM
export CROSS_BUILD_ENVIRON
export BLDENV
export BUILD_WORKDIR
export MIRROR_SNAPSHOT
export BUILD_PUBLIC_URL
export BUILD_SNAPSHOT_URL
export SONIC_OS_VERSION
export FILES_PATH
export PROJECT_ROOT

###############################################################################
## Utility rules
## Define configuration, help etc.
###############################################################################

# Install the updated build hooks if INSHOOKS flag is set
export INSHOOKS=y
$(if $(INSHOOKS),$(shell sudo dpkg -i /usr/local/share/buildinfo/sonic-build-hooks_1.0_all.deb &>/dev/null))

.platform :
ifneq ($(CONFIGURED_PLATFORM),generic)
	$(Q)echo Build system is not configured, please run make configure
	$(Q)exit 1
endif

configure :
	$(Q)mkdir -p $(BULLSEYE_DEBS_PATH)
	$(Q)mkdir -p $(BOOKWORM_DEBS_PATH)
	$(Q)mkdir -p $(TRIXIE_DEBS_PATH)
	$(Q)mkdir -p $(FILES_PATH)
	$(Q)mkdir -p $(BULLSEYE_FILES_PATH)
	$(Q)mkdir -p $(BOOKWORM_FILES_PATH)
	$(Q)mkdir -p $(BOOKWORM_PHONY_PATH)
	$(Q)mkdir -p $(TRIXIE_FILES_PATH)
	$(Q)mkdir -p $(TRIXIE_PHONY_PATH)
	$(Q)mkdir -p $(PYTHON_DEBS_PATH)
	$(Q)mkdir -p $(PYTHON_WHEELS_PATH)
	$(Q)mkdir -p $(DPKG_ADMINDIR_PATH)
	$(Q)mkdir -p $(TARGET_PATH)/vcache
	$(Q)if [ "$(ENABLE_SOURCE_ARCHIVE)" = "y" ]; then mkdir -p $(SOURCE_ARCHIVE_PATH); fi
	$(Q)echo $(PLATFORM) > .platform
	$(Q)echo $(PLATFORM_ARCH) > .arch

distclean : .platform clean
	$(Q)rm -f .platform
	$(Q)rm -f .arch
	$(Q)rm -rf $(SOURCE_ARCHIVE_PATH)

list :
	$(Q)$(foreach target,$(SONIC_TARGET_LIST),echo $(target);)

###############################################################################
## Include other rules
###############################################################################

include $(RULES_PATH)/config
-include $(RULES_PATH)/config.organization
-include $(RULES_PATH)/config.user

ifneq ($(strip $(SONIC_EXTRA_EXPORT_VARS)),)
export $(SONIC_EXTRA_EXPORT_VARS)
endif


###############################################################################
## Version control related exports
###############################################################################
export BUILD_PACKAGES_URL
export TRUSTED_GPG_URLS
export SONIC_VERSION_CONTROL_COMPONENTS
DEFAULT_CONTAINER_REGISTRY := $(SONIC_DEFAULT_CONTAINER_REGISTRY)
export DEFAULT_CONTAINER_REGISTRY
export MIRROR_URLS
export MIRROR_SECURITY_URLS

ifeq ($(SONIC_ENABLE_PFCWD_ON_START),y)
ENABLE_PFCWD_ON_START = y
endif

ifeq ($(SONIC_INCLUDE_SYSTEM_GNMI),y)
INCLUDE_SYSTEM_GNMI = y
endif

ifeq ($(SONIC_INCLUDE_SYSTEM_OTEL),y)
INCLUDE_SYSTEM_OTEL = y
endif

ifeq ($(SONIC_INCLUDE_SYSTEM_BMP),y)
INCLUDE_SYSTEM_BMP = y
endif

ifeq ($(SONIC_INCLUDE_SYSTEM_EVENTD),y)
INCLUDE_SYSTEM_EVENTD = y
endif

ifeq ($(SONIC_INCLUDE_RESTAPI),y)
INCLUDE_RESTAPI = y
endif

ifeq ($(SONIC_ENABLE_SYNCD_RPC),y)
ENABLE_SYNCD_RPC = y
endif

ifeq ($(SONIC_INSTALL_DEBUG_TOOLS),y)
INSTALL_DEBUG_TOOLS = y
endif

# SPLIT_DBGSYM: whether a separate dbgsym package is produced.
# Default y (production): runtime .deb is stripped, symbols go into the dbgsym.
# SONIC_DEBUGGING_ON / SONIC_PROFILING_ON export DEB_BUILD_OPTIONS=nostrip
# (profiling also adds noopt). DWARF then stays in the runtime .deb, no dbgsym
# is emitted, and SPLIT_DBGSYM is n so package rules do not register one.
# If both flags are set, the profiling assignment wins (nostrip noopt).
# Unrelated to INSTALL_DEBUG_TOOLS, which only decides whether debug images
# ship in the installer; debug images can be built either way.
SPLIT_DBGSYM = y
ifeq ($(SONIC_DEBUGGING_ON),y)
DEB_BUILD_OPTIONS_GENERIC := nostrip
SPLIT_DBGSYM = n
endif
ifeq ($(SONIC_PROFILING_ON),y)
DEB_BUILD_OPTIONS_GENERIC := nostrip noopt
SPLIT_DBGSYM = n
endif

ifeq ($(SONIC_SAITHRIFT_V2),y)
SAITHRIFT_V2 = y
SAITHRIFT_VER = v2
endif

ifeq ($(SONIC_INCLUDE_SFLOW),y)
INCLUDE_SFLOW = y
endif

ifeq ($(SONIC_INCLUDE_NAT),y)
INCLUDE_NAT = y
endif

ifeq ($(SONIC_INCLUDE_P4RT),y)
INCLUDE_P4RT = y
endif

# Pre-built Bazel is not available for armhf, so exclude P4RT
# TODO(PINS): Remove when Bazel binaries are available for armhf
ifeq ($(CONFIGURED_ARCH),armhf)
ifeq ($(INCLUDE_P4RT),y)
$(Q)echo "Disabling P4RT due to incompatible CPU architecture: $(CONFIGURED_ARCH)"
endif
override INCLUDE_P4RT = n
endif

# Pre-built Bazel is not available for arm64, so exclude P4RT
# TODO(PINS): Remove when Bazel binaries are available for arm64
ifeq ($(CONFIGURED_ARCH),arm64)
ifeq ($(INCLUDE_P4RT),y)
$(Q)echo "Disabling P4RT due to incompatible CPU architecture: $(CONFIGURED_ARCH)"
endif
override INCLUDE_P4RT = n
endif

ifeq ($(SONIC_INCLUDE_MACSEC),y)
INCLUDE_MACSEC = y
endif

ifeq ($(SONIC_INCLUDE_STP),y)
INCLUDE_STP = y
endif

ifneq ($(SONIC_INCLUDE_TEAMD),)
override INCLUDE_TEAMD = $(SONIC_INCLUDE_TEAMD)
endif

ifneq ($(SONIC_INCLUDE_ROUTER_ADVERTISER),)
override INCLUDE_ROUTER_ADVERTISER = $(SONIC_INCLUDE_ROUTER_ADVERTISER)
endif

ifeq ($(ENABLE_AUTO_TECH_SUPPORT),y)
ENABLE_AUTO_TECH_SUPPORT = y
endif

ifeq ($(SONIC_INCLUDE_MUX),y)
INCLUDE_MUX = y
endif

ifeq ($(SONIC_INCLUDE_BOOTCHART),y)
INCLUDE_BOOTCHART = y
endif

ifeq ($(SONIC_ENABLE_BOOTCHART),y)
ENABLE_BOOTCHART = y
endif

# ASAN builds are only supported on amd64 and arm64; disable on others.
ifeq ($(ENABLE_ASAN),y)
ifeq ($(filter amd64 arm64,$(CONFIGURED_ARCH)),)
$(Q)echo "Disabling address sanitizer due to incompatible CPU architecture: $(CONFIGURED_ARCH)"
override ENABLE_ASAN = n
endif
endif
export ENABLE_ASAN

include $(RULES_PATH)/functions

ifeq ($(SONIC_USE_PDDF_FRAMEWORK),y)
PDDF_SUPPORT = y
else
PDDF_SUPPORT = n
endif
export PDDF_SUPPORT

include $(RULES_PATH)/*.mk
ifneq ($(CONFIGURED_PLATFORM), undefined)
ifeq ($(PDDF_SUPPORT), y)
PDDF_DIR = pddf
PLATFORM_PDDF_PATH = platform/$(PDDF_DIR)
include $(PLATFORM_PDDF_PATH)/rules.mk
endif
include $(PLATFORM_PATH)/rules.mk
endif

$(foreach installer,$(SONIC_INSTALLERS),$(eval $(installer)_PYTHON_WHEELS += $(SCAPY)))

ifeq ($(USERNAME),)
override USERNAME := $(DEFAULT_USERNAME)
else
$(warning USERNAME given on command line: could be visible to other users)
endif

ifeq ($(PASSWORD),)
override PASSWORD := $(DEFAULT_PASSWORD)
else
$(warning PASSWORD given on command line: could be visible to other users)
endif

# ccache configuration - prepend /usr/lib/ccache to PATH so that gcc/g++/cc/c++
# calls are intercepted by ccache symlinks. Cache is stored under target/ccache/
# and persists across builds for near-instant recompilation of unchanged files.
CCACHE_ENV =
ifeq ($(SONIC_CONFIG_USE_CCACHE),y)
ifeq ($(shell command -v ccache >/dev/null 2>&1 || echo notfound),notfound)
$(error SONIC_CONFIG_USE_CCACHE=y but 'ccache' is not installed in the build environment)
endif
CCACHE_DIR := $(abspath $(TARGET_PATH)/ccache/$(BLDENV))
CCACHE_ENV = PATH=/usr/lib/ccache:$$PATH CCACHE_DIR=$(CCACHE_DIR) CCACHE_BASEDIR=$(BUILD_WORKDIR) CCACHE_COMPILERCHECK=content CCACHE_UMASK=022
$(shell mkdir -p $(CCACHE_DIR))
endif

ifeq ($(SONIC_BUILD_JOBS),)
override SONIC_BUILD_JOBS := $(SONIC_CONFIG_BUILD_JOBS)
endif

DOCKER_IMAGE_REF = $*-$(DOCKER_USERNAME):$(DOCKER_USERTAG)
DOCKER_DBG_IMAGE_REF = $*-$(DBG_IMAGE_MARK)-$(DOCKER_USERNAME):$(DOCKER_USERTAG)
export DOCKER_USERNAME DOCKER_USERTAG

ifeq ($(VS_PREPARE_MEM),)
override VS_PREPARE_MEM := $(DEFAULT_VS_PREPARE_MEM)
endif

ifeq ($(KERNEL_PROCURE_METHOD),)
override KERNEL_PROCURE_METHOD := $(DEFAULT_KERNEL_PROCURE_METHOD)
endif

ifeq ($(BUILD_LOG_TIMESTAMP),)
override BUILD_LOG_TIMESTAMP := $(DEFAULT_BUILD_LOG_TIMESTAMP)
endif

MAKEFLAGS += -j $(SONIC_BUILD_JOBS)
export SONIC_CONFIG_MAKE_JOBS

# When SONIC_CONFIG_USE_DOCKER_CACHE is enabled, allow Docker layer caching
DOCKER_BUILD ?= docker build
DOCKER_BUILD_OPTS ?=

ifneq ($(strip $(SONIC_CONFIG_USE_DOCKER_CACHE)),y)
DOCKER_NO_CACHE_FLAG = --no-cache
endif

ifeq ($(CONFIGURED_PLATFORM),vs)
export BUILD_MULTIASIC_KVM
endif

ifeq ($(CROSS_BUILD_ENVIRON),y)
DEB_BUILD_OPTIONS_GENERIC += nocheck
export $(dpkg-architecture -a$(CONFIGURED_ARCH))
ifeq ($(ENABLE_PY2_MODULES),n)
ANT_DEB_CROSS_PROFILES=nopython2
endif
ANT_DEB_CROSS_OPT := -a$(CONFIGURED_ARCH) -Pcross,nocheck,$(ANT_DEB_CROSS_PROFILES)
ANT_DEB_CONFIG := CONFIG_SITE=/etc/dpkg-cross/cross-config.$(CONFIGURED_ARCH)

VIRTENV_BASE_CROSS_PYTHON2 = /python_virtualenv/env2/
VIRTENV_BASE_CROSS_PYTHON3 = /python_virtualenv/env3/
VIRTENV_BIN_CROSS_PYTHON2 = $(VIRTENV_BASE_CROSS_PYTHON2)/bin/
VIRTENV_BIN_CROSS_PYTHON3 = $(VIRTENV_BASE_CROSS_PYTHON3)/bin/
VIRTENV_LIB_CROSS_PYTHON2 = $(VIRTENV_BASE_CROSS_PYTHON2)/lib/
VIRTENV_LIB_CROSS_PYTHON3 = $(VIRTENV_BASE_CROSS_PYTHON3)/lib/

CROSS_HOST_TYPE = $(shell dpkg-architecture -a $(CONFIGURED_ARCH) -q DEB_HOST_MULTIARCH)

ifeq ($(CONFIGURED_ARCH),armhf)
GOARCH=arm
else ifeq ($(CONFIGURED_ARCH),arm64)
GOARCH=arm64
endif

CROSS_COMPILE = $(CROSS_HOST_TYPE)-
CC = $(CROSS_COMPILE)gcc
CXX = $(CROSS_COMPILE)g++
AR = $(CROSS_COMPILE)ar
LD = $(CROSS_COMPILE)ld
CROSS_LIB_PATH = /usr/$(CROSS_HOST_TYPE)/lib/
CROSS_BIN_PATH = /usr/$(CROSS_HOST_TYPE)/bin/
CROSS_PKGS_LIB_PATH = /usr/lib/$(CROSS_HOST_TYPE)

CROSS_LIBPERL_VERSION = $(shell dpkg -s libperl-dev:$(CONFIGURED_ARCH)|grep Version|awk  '{split($$2,v,"-"); print v[1];}')
CROSS_PERL_CORE_PATH = $(CROSS_PKGS_LIB_PATH)/perl/$(CROSS_LIBPERL_VERSION)/CORE/

CROSS_COMPILE_FLAGS := CGO_ENABLED=1 GOOS=linux GOARCH=$(GOARCH) CROSS_COMPILE=$(CROSS_COMPILE) OVERRIDE_HOST_TYPE=$(CROSS_HOST_TYPE) CROSS_LIB_PATH=$(CROSS_LIB_PATH) CROSS_BIN_PATH=$(CROSS_BIN_PATH) CROSS_HOST_TYPE=$(CROSS_HOST_TYPE) CROSS_PKGS_LIB_PATH=$(CROSS_PKGS_LIB_PATH) CROSS_PERL_CORE_PATH=$(CROSS_PERL_CORE_PATH) CC=$(CC) CXX=$(CXX) AR=$(AR) LD=$(LD)
else ifeq ($(BUILD_SKIP_TEST),y)
DEB_BUILD_OPTIONS_GENERIC += nocheck
endif

ifeq ($(CROSS_BUILD_ENVIRON),y)
ifeq ($(CONFIGURED_ARCH),armhf)
RUST_CROSS_COMPILE_TARGET = armv7-unknown-linux-gnueabihf
else ifeq ($(CONFIGURED_ARCH),arm64)
RUST_CROSS_COMPILE_TARGET = aarch64-unknown-linux-gnu
endif
export RUST_CROSS_COMPILE_TARGET
endif

###############################################################################
## Routing stack related exports
###############################################################################

export SONIC_ROUTING_STACK
export FRR_USER_UID
export FRR_USER_GID
export INCLUDE_FIPS
export ENABLE_FIPS
export ENABLE_REDIS_WRITE_PROTECTION
export ENABLE_DIALOUT

###############################################################################
## Build Options
###############################################################################
export DEB_BUILD_OPTIONS = hardening=+all $(DEB_BUILD_OPTIONS_GENERIC)

###############################################################################
## Dumping key config attributes associated to current building exercise
###############################################################################

ifndef SONIC_BUILD_QUIETER
$(info SONiC Build System)
$(info )
$(info Build Configuration)
$(info "CONFIGURED_PLATFORM"             : "$(if $(PLATFORM),$(PLATFORM),$(CONFIGURED_PLATFORM))")
$(info "CONFIGURED_ARCH"                 : "$(if $(PLATFORM_ARCH),$(PLATFORM_ARCH),$(CONFIGURED_ARCH))")
$(info "SONIC_CONFIG_PRINT_DEPENDENCIES" : "$(SONIC_CONFIG_PRINT_DEPENDENCIES)")
$(info "SONIC_BUILD_JOBS"                : "$(SONIC_BUILD_JOBS)")
$(info "SONIC_CONFIG_MAKE_JOBS"          : "$(SONIC_CONFIG_MAKE_JOBS)")
$(info "USE_NATIVE_DOCKERD_FOR_BUILD"    : "$(SONIC_CONFIG_USE_NATIVE_DOCKERD_FOR_BUILD)")
$(info "USE_DOCKER_CACHE"               : "$(SONIC_CONFIG_USE_DOCKER_CACHE)")
$(info "SONIC_CONFIG_USE_CCACHE"         : "$(SONIC_CONFIG_USE_CCACHE)")
$(info "USERNAME"                        : "$(USERNAME)")
$(info "PASSWORD"                        : "<redacted>")
$(info "CHANGE_DEFAULT_PASSWORD"         : "$(CHANGE_DEFAULT_PASSWORD)")
$(info "SECURE_UPGRADE_MODE"             : "$(SECURE_UPGRADE_MODE)")
$(info "SECURE_UPGRADE_DEV_SIGNING_KEY"  : "$(SECURE_UPGRADE_DEV_SIGNING_KEY)")
$(info "SECURE_UPGRADE_SIGNING_CERT"     : "$(SECURE_UPGRADE_SIGNING_CERT)")
$(info "SECURE_UPGRADE_KERNEL_CAFILE"    : "$(SECURE_UPGRADE_KERNEL_CAFILE)")
$(info "SECURE_UPGRADE_PROD_SIGNING_TOOL": "$(SECURE_UPGRADE_PROD_SIGNING_TOOL)")
$(info "SECURE_UPGRADE_PROD_TOOL_ARGS"   : "$(SECURE_UPGRADE_PROD_TOOL_ARGS)")
$(info "SECURE_UPGRADE_VERIFY_MODULE_SIGNATURES": "$(SECURE_UPGRADE_VERIFY_MODULE_SIGNATURES)")
$(info "ONIE_IMAGE_PART_SIZE"            : "$(ONIE_IMAGE_PART_SIZE)")
$(info "SHUTDOWN_BGP_ON_START"           : "$(SHUTDOWN_BGP_ON_START)")
$(info "ENABLE_PFCWD_ON_START"           : "$(ENABLE_PFCWD_ON_START)")
$(info "SONIC_BUFFER_MODEL"              : "$(SONIC_BUFFER_MODEL)")
$(info "INSTALL_DEBUG_TOOLS"             : "$(INSTALL_DEBUG_TOOLS)")
$(info "ROUTING_STACK"                   : "$(SONIC_ROUTING_STACK)")
$(info "FRR_USER_UID"                    : "$(FRR_USER_UID)")
$(info "FRR_USER_GID"                    : "$(FRR_USER_GID)")
$(info "ENABLE_FRR_TCMALLOC"             : "$(ENABLE_FRR_TCMALLOC)")
$(info "ENABLE_SYNCD_RPC"                : "$(ENABLE_SYNCD_RPC)")
$(info "SAITHRIFT_V2"                    : "$(SAITHRIFT_V2)")
$(info "ENABLE_ORGANIZATION_EXTENSIONS"  : "$(ENABLE_ORGANIZATION_EXTENSIONS)")
$(info "HTTP_PROXY"                      : "$(HTTP_PROXY)")
$(info "HTTPS_PROXY"                     : "$(HTTPS_PROXY)")
$(info "NO_PROXY"                        : "$(NO_PROXY)")
$(info "ENABLE_ZTP"                      : "$(ENABLE_ZTP)")
$(info "ENABLE_BMC_ZTP"                  : "$(ENABLE_BMC_ZTP)")
$(info "INCLUDE_PDE"                     : "$(INCLUDE_PDE)")
$(info "SONIC_DEBUGGING_ON"              : "$(SONIC_DEBUGGING_ON)")
$(info "SONIC_PROFILING_ON"              : "$(SONIC_PROFILING_ON)")
$(info "KERNEL_PROCURE_METHOD"           : "$(KERNEL_PROCURE_METHOD)")
$(info "BUILD_TIMESTAMP"                 : "$(BUILD_TIMESTAMP)")
$(info "BUILD_LOG_TIMESTAMP"             : "$(BUILD_LOG_TIMESTAMP)")
$(info "SONIC_IMAGE_VERSION"             : "$(SONIC_IMAGE_VERSION)")
$(info "BLDENV"                          : "$(BLDENV)")
$(info "VS_PREPARE_MEM"                  : "$(VS_PREPARE_MEM)")
$(info "INCLUDE_MGMT_FRAMEWORK"          : "$(INCLUDE_MGMT_FRAMEWORK)")
$(info "INCLUDE_ICCPD"                   : "$(INCLUDE_ICCPD)")
$(info "INCLUDE_STP"                     : "$(INCLUDE_STP)")
$(info "INCLUDE_SYSTEM_GNMI"             : "$(INCLUDE_SYSTEM_GNMI)")
$(info "INCLUDE_SYSTEM_BMP"              : "$(INCLUDE_SYSTEM_BMP)")
$(info "INCLUDE_SYSTEM_OTEL"             : "$(INCLUDE_SYSTEM_OTEL)")
$(info "INCLUDE_SYSTEM_EVENTD"           : "$(INCLUDE_SYSTEM_EVENTD)")
$(info "ENABLE_HOST_SERVICE_ON_START"    : "$(ENABLE_HOST_SERVICE_ON_START)")
$(info "INCLUDE_RESTAPI"                 : "$(INCLUDE_RESTAPI)")
$(info "INCLUDE_SFLOW"                   : "$(INCLUDE_SFLOW)")
$(info "INCLUDE_NAT"                     : "$(INCLUDE_NAT)")
$(info "INCLUDE_DHCP_RELAY"              : "$(INCLUDE_DHCP_RELAY)")
$(info "INCLUDE_DHCP_SERVER"             : "$(INCLUDE_DHCP_SERVER)")
$(info "INCLUDE_P4RT"                    : "$(INCLUDE_P4RT)")
$(info "INCLUDE_VS_DASH_SAI"             : "$(INCLUDE_VS_DASH_SAI)")
$(info "INCLUDE_KUBERNETES"              : "$(INCLUDE_KUBERNETES)")
$(info "INCLUDE_KUBERNETES_MASTER"       : "$(INCLUDE_KUBERNETES_MASTER)")
$(info "INCLUDE_MACSEC"                  : "$(INCLUDE_MACSEC)")
$(info "INCLUDE_MUX"                     : "$(INCLUDE_MUX)")
$(info "INCLUDE_TEAMD"                   : "$(INCLUDE_TEAMD)")
$(info "INCLUDE_DASH_HA"                 : "$(INCLUDE_DASH_HA)")
$(info "INCLUDE_ROUTER_ADVERTISER"       : "$(INCLUDE_ROUTER_ADVERTISER)")
$(info "INCLUDE_SNMP"                    : "$(INCLUDE_SNMP)")
$(info "INCLUDE_LLDP"                    : "$(INCLUDE_LLDP)")
$(info "INCLUDE_REDFISH"                 : "$(INCLUDE_REDFISH)")
$(info "INCLUDE_BOOTCHART                : "$(INCLUDE_BOOTCHART)")
$(info "ENABLE_BOOTCHART                 : "$(ENABLE_BOOTCHART)")
$(info "ENABLE_RAM2DISK                  : "$(ENABLE_RAM2DISK)")
$(info "INCLUDE_FIPS"                    : "$(INCLUDE_FIPS)")
$(info "ENABLE_TRANSLIB_WRITE"           : "$(ENABLE_TRANSLIB_WRITE)")
$(info "ENABLE_NATIVE_WRITE"             : "$(ENABLE_NATIVE_WRITE)")
$(info "ENABLE_DIALOUT"                  : "$(ENABLE_DIALOUT)")
$(info "ENABLE_AUTO_TECH_SUPPORT"        : "$(ENABLE_AUTO_TECH_SUPPORT)")
$(info "PDDF_SUPPORT"                    : "$(PDDF_SUPPORT)")
$(info "MULTIARCH_QEMU_ENVIRON"          : "$(MULTIARCH_QEMU_ENVIRON)")
$(info "SONIC_VERSION_CONTROL_COMPONENTS": "$(SONIC_VERSION_CONTROL_COMPONENTS)")
$(info "ENABLE_ASAN"                     : "$(ENABLE_ASAN)")
$(info "DEFAULT_CONTAINER_REGISTRY"      : "$(SONIC_DEFAULT_CONTAINER_REGISTRY)")
ifeq ($(CONFIGURED_PLATFORM),vs)
$(info "BUILD_MULTIASIC_KVM"             : "$(BUILD_MULTIASIC_KVM)")
endif
$(info "CROSS_BUILD_ENVIRON"             : "$(CROSS_BUILD_ENVIRON)")
$(info "INCLUDE_EXTERNAL_PATCHES"        : "$(INCLUDE_EXTERNAL_PATCHES)")
$(info "ENABLE_MULTIDB"                  : "$(ENABLE_MULTIDB)")
$(info "ENABLE_SBOM"                     : "$(ENABLE_SBOM)")
$(info "SBOM_FORMAT"                     : "$(SBOM_FORMAT)")
$(info "SBOM_SCAN_TOOL"                  : "$(SBOM_SCAN_TOOL)")
$(info "SBOM_INCLUDE_LICENSES"           : "$(SBOM_INCLUDE_LICENSES)")
$(info "SBOM_STRICT"                     : "$(SBOM_STRICT)")
$(info )
else
$(info SONiC Build System for $(CONFIGURED_PLATFORM):$(CONFIGURED_ARCH))
endif

# Definition of SONIC_RFS_TARGETS
define rfs_get_installer_dependencies
$(call rfs_build_target_name,$(1),$($(1)_MACHINE))
endef

define rfs_build_target_name
$(1)__$(2)__rfs.squashfs
endef

define rfs_define_target
$(eval rfs_target=$(call rfs_build_target_name,$(1),$($(1)_MACHINE)))
$(eval $(rfs_target)_INSTALLER=$(1))
$(eval $(rfs_target)_MACHINE=$($(1)_MACHINE))
$(eval SONIC_RFS_TARGETS+=$(rfs_target))

$(if $($(1)_DEPENDENT_MACHINE),\
	$(foreach dep,$($(1)_DEPENDENT_MACHINE),\
		$(eval dependent_rfs_target=$(call rfs_build_target_name,$(1),$(dep)))
		$(eval $(dependent_rfs_target)_INSTALLER=$(1))
		$(eval $(dependent_rfs_target)_MACHINE=$(dep))
		$(eval SONIC_RFS_TARGETS+=$(dependent_rfs_target))
		$(eval $(rfs_target)_DEPENDENT_RFS+=$(dependent_rfs_target))))
endef

$(foreach installer,$(SONIC_INSTALLERS),$(eval $(call rfs_define_target,$(installer))))
$(foreach installer, $(SONIC_INSTALLERS), $(eval $(installer)_RFS_DEPENDS=$(call rfs_get_installer_dependencies,$(installer))))

SONIC_TARGET_LIST += $(addprefix $(TARGET_PATH)/, $(SONIC_RFS_TARGETS))

# Overwrite the buildinfo in slave container
ifeq ($(filter clean,$(MAKECMDGOALS)),)
$(shell DBGOPT='$(DBGOPT)' scripts/prepare_slave_container_buildinfo.sh $(SLAVE_DIR) $(CONFIGURED_ARCH) $(BLDENV))
endif

# The cache include evaluates the package dependency rules while Make parses
# them, before any package recipe can emit its own build marker.
ifeq ($(SONIC_VS_IMAGE_TIMINGS):$(BLDENV):$(MAKECMDGOALS),1:trixie:$(TARGET_PATH)/sonic-vs.bin)
ifeq ($(CONFIGURED_PLATFORM):$(CONFIGURED_ARCH):$(filter y,$(CROSS_BUILD_ENVIRON) $(MULTIARCH_QEMU_ENVIRON)),vs:amd64:)
vs_trixie_cache_marker = $(info [ vs timing ] [ trixie-cache-eval ] [ $(1) ])
endif
endif
$(call vs_trixie_cache_marker,start)
include Makefile.cache
$(call vs_trixie_cache_marker,end)

# Track Bazel kernel inputs for downstream Make consumers.
ifeq ($(BUILD_WITH_BAZEL_WHEN_AVAILABLE),y)
$(foreach pkg,$(SONIC_RFS_TARGETS) $(IXGBE_DRIVER) $(GENL_PACKET_MODULE), \
        $(eval $(pkg)_DEP_FILES += $(SONIC_BAZEL_KERNEL_INPUTS) tools/bazel/kernel/packages.py MODULE.bazel))
endif


###############################################################################
## Generic rules section
## All rules must go after includes for proper targets expansion
###############################################################################

export kernel_procure_method=$(KERNEL_PROCURE_METHOD)
export vs_build_prepare_mem=$(VS_PREPARE_MEM)

###############################################################################
## Canned sequences
###############################################################################
## When multiple builds are triggered on the same build server that causes the docker image naming problem because
## all the build jobs are trying to create the same docker image with latest as tag.
## This happens only when sonic docker images are built using native host dockerd.
##
##     docker-swss:latest <=SAVE/LOAD=> docker-swss-<user>:<tag>

# $(call docker-get-tag,tag)
# Bazel archives carry :latest. Native Make archives for local packages carry the image version.
#
# $(1) => Docker name

define docker-get-tag
$(if $(filter $(1).gz,$(SONIC_BAZEL_DOCKER_IMAGES) $(SONIC_BAZEL_DBG_DOCKER_IMAGES)),latest,$(if $(and $(filter y,$(SONIC_CONFIG_USE_NATIVE_DOCKERD_FOR_BUILD)),$(filter $(1).gz,$(SONIC_PACKAGES_LOCAL))),$(SONIC_IMAGE_VERSION),latest))
endef

# $(call docker-image-save,from,to)
# Sonic docker images are always created with username as extension. During the save operation,
# it removes the username extension from docker image and saved them as compressed tar file for SONiC image generation.
# The save operation is protected with lock for parallel build.
#
# $(1) => Docker name
# $(2) => Docker target name

# $(call sbom_emit_fragment,artifact,recipe_type,src_path,url,depends,rdepends,main_deb)
# Emit a per-artifact CycloneDX SBOM fragment next to the artifact.
# The make-side $(if) short-circuits when ENABLE_SBOM != y so non-SBOM
# builds skip Python startup entirely (otherwise ~30s of cumulative
# overhead across ~120 recipe hooks). When y, the script still self-gates
# defensively.
#
# Failure handling honors SBOM_STRICT:
#   SBOM_STRICT=y  → fragment-emit failures abort the recipe (consistent
#                    with the strict contract: user opted in, surface
#                    every problem). The artifact is dated to the epoch
#                    first, so a retry rebuilds it.
#   SBOM_STRICT=n  → failures swallowed via `|| true` so a script bug
#                    can never break a build (defensive fallback).
#
# Recipes can set $(ARTIFACT)_LICENSE = "<SPDX expression>" to provide an
# explicit license for SONiC-native artifacts where no debian/copyright
# ships and the DEP-5 resolver would otherwise emit NOASSERTION.
sbom_emit_fragment = $(if $(filter y,$(ENABLE_SBOM)),ARTIFACT="$(1)" RECIPE_TYPE="$(2)" SRC_PATH="$(3)" URL="$(4)" DEPENDS="$(5)" RDEPENDS="$(6)" MAIN_DEB="$(7)" ARTIFACT_LICENSE="$($(notdir $(1))_LICENSE)" ENABLE_SBOM="$(ENABLE_SBOM)" CONFIGURED_PLATFORM="$(CONFIGURED_PLATFORM)" CONFIGURED_ARCH="$(CONFIGURED_ARCH)" SONIC_IMAGE_VERSION="$(SONIC_IMAGE_VERSION)" python3 ./scripts/sbom_fragment.py$(if $(filter y,$(SBOM_STRICT)), || { touch -c -d @0 "$(1)"; exit 1; }, || true),:)

# $(call sbom_emit_companions,main_deb)
# Emit the fragments of the derived and extra debs main_deb's recipe produced.
# Their own rules emit too, but in a parallel build make can skip those: it
# saw the FIPS extras mid-download, newer than symcrypt-openssl.
sbom_emit_companion = [ ! -e $(DEBS_PATH)/$(1) ] || { $(call sbom_emit_fragment,$(DEBS_PATH)/$(1),$(2),$($(1)_SRC_PATH),,$($(1)_DEPENDS),$($(1)_RDEPENDS),$($(1)_MAIN_DEB)) ; } ;
sbom_emit_companions = $(if $(filter y,$(ENABLE_SBOM)),$(foreach deb,$($(1)_DERIVED_DEBS),$(call sbom_emit_companion,$(deb),DERIVED_DEB))$(foreach deb,$($(1)_EXTRA_DEBS),$(call sbom_emit_companion,$(deb),EXTRA_DEB)):,:)

# Test containers that DON'T ship in any .bin installer payload but DO
# get built (controlled by their respective INCLUDE_* flags) and need
# their own standalone SBOM for security tooling. Each gets a sidecar
# target/<container>.gz.sbom.cdx.json at build time. Containers that
# ship in a .bin are covered by the per-.bin aggregate SBOM and don't
# need a duplicate sidecar.
SBOM_TEST_CONTAINERS = docker-ptf.gz docker-ptf-sai.gz docker-sonic-mgmt.gz

# $(call sbom_emit_per_container,docker_name,artifact_path)
# Emit a per-container CycloneDX SBOM. Fires only for SBOM_TEST_CONTAINERS
# and only when ENABLE_SBOM=y. SBOM_SCAN_TOOL is honored so operators
# can opt into syft cross-check per-container (default: skip the
# per-container scanner pass to keep build time manageable).
sbom_emit_per_container = $(if $(filter y,$(ENABLE_SBOM)),$(if $(filter $(notdir $(2)),$(SBOM_TEST_CONTAINERS)),TARGET_PATH="$(TARGET_PATH)" CONFIGURED_PLATFORM="$(CONFIGURED_PLATFORM)" CONFIGURED_ARCH="$(CONFIGURED_ARCH)" SONIC_IMAGE_VERSION="$(SONIC_IMAGE_VERSION)" SONIC_VERSION_CONTROL_COMPONENTS="$(SONIC_VERSION_CONTROL_COMPONENTS)" ENABLE_SBOM="$(ENABLE_SBOM)" SBOM_FORMAT="$(SBOM_FORMAT)" SBOM_SCAN_TOOL="$(if $(SBOM_PER_CONTAINER_SCAN_TOOL),$(SBOM_PER_CONTAINER_SCAN_TOOL),none)" SBOM_INCLUDE_LICENSES="$(SBOM_INCLUDE_LICENSES)" SBOM_STRICT="$(SBOM_STRICT)" python3 ./scripts/build_sbom.py --container "$(notdir $(2))"$(if $(filter y,$(SBOM_STRICT)),, || true),:),:)

define docker-image-save
    @echo "Attempting docker image lock for $(1) save" $(LOG)
    $(call MOD_LOCK,$(1),$(DOCKER_LOCKDIR),$(DOCKER_LOCKFILE_SUFFIX),$(DOCKER_LOCKFILE_TIMEOUT))
    @echo "Obtained docker image lock for $(1) save" $(LOG)
    @echo "Tagging docker image $(1)-$(DOCKER_USERNAME):$(DOCKER_USERTAG) as $(1):$(call docker-get-tag,$(1))" $(LOG)
    docker tag $(1)-$(DOCKER_USERNAME):$(DOCKER_USERTAG) $(1):$(call docker-get-tag,$(1)) $(LOG)
    @echo "Saving docker image $(1):$(call docker-get-tag,$(1))" $(LOG)
        docker save $(1):$(call docker-get-tag,$(1)) | pigz -c > $(2)
    # Emit SBOM fragment for the saved docker archive (no-op when ENABLE_SBOM != y).
    # SRC_PATH is the docker's own build context ($(DOCKERS_PATH)/<name>, or a
    # platform directory). Without it nothing records that a lockfile under
    # e.g. dockers/docker-gnmi-watchdog/watchdog belongs to something the image
    # ships, so its crates were classified as build toolchain and dropped out
    # of the scanned component set. Empty for a -dbg archive, as before.
    $(call sbom_emit_fragment,$(2),DOCKER_IMAGE,$($(notdir $(2))_PATH),,,,)
    # For test containers that don't ship in any .bin (docker-ptf,
    # docker-sonic-mgmt, etc.), emit a standalone per-container SBOM
    # so they can be security-scanned independently. No-op for the
    # ~30 other containers (covered by the per-.bin aggregate SBOM).
    $(call sbom_emit_per_container,$(1),$(2))
    if [ x$(SONIC_CONFIG_USE_NATIVE_DOCKERD_FOR_BUILD) == x"y" ]; then
        @echo "Removing docker image $(1):$(call docker-get-tag,$(1))" $(LOG)
        docker rmi -f $(1):$(call docker-get-tag,$(1)) $(LOG)
    fi
    $(call MOD_UNLOCK,$(1))
    @echo "Released docker image lock for $(1) save" $(LOG)
    @echo "Removing docker image $(1)-$(DOCKER_USERNAME):$(DOCKER_USERTAG)" $(LOG)
    docker rmi -f $(1)-$(DOCKER_USERNAME):$(DOCKER_USERTAG) $(LOG)
endef

# $(call docker-image-load,from)
# Sonic docker images are always created with username as extension. During the load operation,
# it loads the docker image from compressed tar file and tag them with username as extension.
# The load operation is protected with lock for parallel build.
#
# $(1) => Docker name
# $(2) => Optional output file for the loaded vendor's SAI API version
define docker-image-load
    @echo "Attempting docker image lock for $(1) load" $(LOG)
    $(call MOD_LOCK,$(1),$(DOCKER_LOCKDIR),$(DOCKER_LOCKFILE_SUFFIX),$(DOCKER_LOCKFILE_TIMEOUT))
    @echo "Obtained docker image lock for $(1) load" $(LOG)
    @echo "Loading docker image $(TARGET_PATH)/$(1).gz" $(LOG)
    docker load -i $(TARGET_PATH)/$(1).gz $(LOG)
    @echo "Tagging docker image $(1):$(call docker-get-tag,$(1)) as $(1)-$(DOCKER_USERNAME):$(DOCKER_USERTAG)" $(LOG)
    docker tag $(1):$(call docker-get-tag,$(1)) $(1)-$(DOCKER_USERNAME):$(DOCKER_USERTAG) $(LOG)
    $(if $(2),python3 scripts/check_sai_api_version.py --image "$(1)-$(DOCKER_USERNAME):$(DOCKER_USERTAG)" --output "$(2)" $(LOG))
    if [ x$(SONIC_CONFIG_USE_NATIVE_DOCKERD_FOR_BUILD) == x"y" ]; then
        @echo "Removing docker image $(1):latest" $(LOG)
        docker rmi -f $(1):$(call docker-get-tag,$(1)) $(LOG)
    fi
    $(call MOD_UNLOCK,$(1))
    @echo "Released docker image lock for $(1) load" $(LOG)
endef

###############################################################################
## Local targets
###############################################################################

# Copy debian packages from local directory
# Add new package for copy:
#     SOME_NEW_DEB = some_new_deb.deb
#     $(SOME_NEW_DEB)_PATH = path/to/some_new_deb.deb
#     SONIC_COPY_DEBS += $(SOME_NEW_DEB)
$(addprefix $(DEBS_PATH)/, $(SONIC_COPY_DEBS)) : $(DEBS_PATH)/% : .platform \
	$(call dpkg_depend,$(DEBS_PATH)/%.dep)

	$(HEADER)

	# Load the target deb from DPKG cache
	$(call LOAD_CACHE,$*,$@)

	# Skip building the target if it is already loaded from cache
	if [ -z '$($*_CACHE_LOADED)' ] ; then

		$(foreach deb,$* $($*_DERIVED_DEBS), \
			{ cp $($(deb)_PATH)/$(deb) $(DEBS_PATH)/ $(LOG) || exit 1 ; } ; )

		# Save the target deb into DPKG cache
		$(call SAVE_CACHE,$*,$@)

	fi

	# Emit SBOM fragment for the copied deb.
	$(call sbom_emit_fragment,$(DEBS_PATH)/$*,COPY_DEB,,,$($*_DEPENDS),$($*_RDEPENDS),)
	$(call sbom_emit_companions,$*)

	$(FOOTER)


SONIC_TARGET_LIST += $(addprefix $(DEBS_PATH)/, $(SONIC_COPY_DEBS))

# Copy regular files from local directory
# Add new package for copy:
#     SOME_NEW_FILE = some_new_file
#     $(SOME_NEW_FILE)_PATH = path/to/some_new_file
#     SONIC_COPY_FILES += $(SOME_NEW_FILE)
$(addprefix $(FILES_PATH)/, $(SONIC_COPY_FILES)) : $(FILES_PATH)/% : $$($$*_PATH)/$$* .platform
	$(HEADER)
	cp $($*_PATH)/$* $(FILES_PATH)/ $(LOG) || exit 1
	$(FOOTER)

SONIC_TARGET_LIST += $(addprefix $(FILES_PATH)/, $(SONIC_COPY_FILES))

###############################################################################
## Online targets
###############################################################################

# Download debian packages from online location
# Add new package for download:
#     SOME_NEW_DEB = some_new_deb.deb
#     $(SOME_NEW_DEB)_URL = https://url/to/this/deb.deb
#     SONIC_ONLINE_DEBS += $(SOME_NEW_DEB)
$(addprefix $(DEBS_PATH)/, $(SONIC_ONLINE_DEBS)) : $(DEBS_PATH)/% : .platform \
	$(call dpkg_depend,$(DEBS_PATH)/%.dep)

	$(HEADER)
	# Load the target deb from DPKG cache
	$(call LOAD_CACHE,$*,$@)

	# Skip building the target if it is already loaded from cache or exists in target/ directory
	if [ -z '$($*_CACHE_LOADED)' ] && [ ! -e $(DEBS_PATH)/$* ] ; then

		$(foreach deb,$* $($*_DERIVED_DEBS), \
			{ SKIP_BUILD_HOOK=$($*_SKIP_VERSION) curl -L -f -o $(DEBS_PATH)/$(deb) $($(deb)_CURL_OPTIONS) $($(deb)_URL) $(LOG) || { exit 1 ; } } ; )

		# Save the target deb into DPKG cache
		$(call SAVE_CACHE,$*,$@)
	fi
	# Emit SBOM fragment for the downloaded vendor/online deb.
	$(call sbom_emit_fragment,$(DEBS_PATH)/$*,ONLINE_DEB,,$($*_URL),$($*_DEPENDS),$($*_RDEPENDS),)
	$(call sbom_emit_companions,$*)
	$(FOOTER)

SONIC_TARGET_LIST += $(addprefix $(DEBS_PATH)/, $(SONIC_ONLINE_DEBS))

# Download regular files from online location
# Files are stored in deb packages directory for convenience
# Add new file for download:
#     SOME_NEW_FILE = some_new_file
#     $(SOME_NEW_FILE)_URL = https://url/to/this/file
#     SONIC_ONLINE_FILES += $(SOME_NEW_FILE)
$(addprefix $(FILES_PATH)/, $(SONIC_ONLINE_FILES)) : $(FILES_PATH)/% : .platform
	$(HEADER)
	SKIP_BUILD_HOOK=$($*_SKIP_VERSION) curl -L -f -o $@ $($*_CURL_OPTIONS) $($*_URL) $(LOG)
	$(FOOTER)

SONIC_TARGET_LIST += $(addprefix $(FILES_PATH)/, $(SONIC_ONLINE_FILES))

###############################################################################
## Build targets
###############################################################################

# Build project using build.sh script
# They are essentially a one-time build projects that get sources from some URL
# and compile them
# Add new file for build:
#     SOME_NEW_FILE = some_new_deb.deb
#     $(SOME_NEW_FILE)_SRC_PATH = $(SRC_PATH)/project_name
#     $(SOME_NEW_FILE)_DEPENDS = $(SOME_OTHER_DEB1) $(SOME_OTHER_DEB2) ...
#     $(SOME_NEW_FILE)_PHONIES = $(SOME_PHONY_NAME) ...
#     SONIC_MAKE_FILES += $(SOME_NEW_FILE)
$(addprefix $(FILES_PATH)/, $(SONIC_MAKE_FILES)) : $(FILES_PATH)/% : .platform $$(addsuffix -install,$$(addprefix $(DEBS_PATH)/,$$($$*_DEPENDS))) $$(addprefix $(PHONY_PATH)/,$$($$*_PHONIES)) \
			$$(addprefix $(DEBS_PATH)/,$$($$*_AFTER)) \
			$(call dpkg_depend,$(FILES_PATH)/%.dep)
	$(HEADER)

	# Load the target deb from DPKG cache
	$(call LOAD_CACHE,$*,$@)

		# Skip building the target if it is already loaded from cache
		if [ -z '$($*_CACHE_LOADED)' ] ; then
		# Remove target to force rebuild
		rm -f $(addprefix $(FILES_PATH)/, $*)
		# Apply series of patches if exist
		if [ -f $($*_SRC_PATH).patch/series ]; then pushd $($*_SRC_PATH) && ( quilt pop -a -f 1>/dev/null 2>&1 || true ) && QUILT_PATCHES=../$(notdir $($*_SRC_PATH)).patch quilt push -a; popd; fi $(LOG)
		# Build project and take package
		make DEST=$(shell pwd)/$(FILES_PATH) -C $($*_SRC_PATH) $(shell pwd)/$(FILES_PATH)/$* $(LOG)
		# Archive patched source for static analysis (patches still applied)
		$(call ARCHIVE_PATCHED_SOURCE,$*)
		# Clean up
		if [ -f $($*_SRC_PATH).patch/series ]; then pushd $($*_SRC_PATH) && quilt pop -a -f; [ -d .pc ] && rm -rf .pc; popd; fi $(LOG)

		# Save the target deb into DPKG cache
		$(call SAVE_CACHE,$*,$@)

	fi

	# Uninstall unneeded build dependency
	$(call UNINSTALL_DEBS,$($*_UNINSTALLS))

	$(FOOTER)

SONIC_TARGET_LIST += $(addprefix $(FILES_PATH)/, $(SONIC_MAKE_FILES))


# Phony build target
#
# Can be used to enforce strict build order in dependencies that cannot otherwise
# be done.
#
# Does not actually use .PHONY but instead a file.  This is to prevent unnecessary
# rebuilds of things like containers which would otherwise think a change occurred.
#
# Also omitted is dpkg_depend() since this is not a cacheable item.
#
# Add new phony:
#     SOME_PHONY = some_phony
#     $(SOME_PHONY)_DEPENDS = $(SOME_DEB) ...
#     $(SOME_PHONY)_WHEEL_DEPENDS = $(SOME_WHEEL) ...
#     SONIC_PHONIES += $(SOME_PHONY)
$(addprefix $(PHONY_PATH)/, $(SONIC_PHONIES)) : $(PHONY_PATH)/% : .platform \
			$$(addsuffix -install,$$(addprefix $(DEBS_PATH)/,$$($$*_DEPENDS))) \
			$$(addsuffix -install,$$(addprefix $(PYTHON_WHEELS_PATH)/,$$($$*_WHEEL_DEPENDS))) \
			$$(addprefix $(FILES_PATH)/,$$($$*_FILES))
	$(HEADER)
	touch $@
	$(FOOTER)

SONIC_TARGET_LIST += $(addprefix $(PHONY_PATH)/, $(SONIC_PHONIES))


###############################################################################
## Debian package related targets
###############################################################################

# Build project using build.sh script
# They are essentially a one-time build projects that get sources from some URL
# and compile them
# Add new package for build:
#     SOME_NEW_DEB = some_new_deb.deb
#     $(SOME_NEW_DEB)_SRC_PATH = $(SRC_PATH)/project_name
#     $(SOME_NEW_DEB)_DEPENDS = $(SOME_OTHER_DEB1) $(SOME_OTHER_DEB2) ...
#     $(SOME_NEW_DEB)_PHONIES = $(SOME_PHONY_NAME) ...
#     SONIC_MAKE_DEBS += $(SOME_NEW_DEB)

# Archive patched source tree for static analysis.
# Called inside the cache-miss guard, after the build completes and before
# quilt pop removes the applied patches.
# Copies the working source directory (with patches applied) to
# $(SOURCE_ARCHIVE_PATH) so a downstream static analysis job can consume it.
define ARCHIVE_PATCHED_SOURCE
	if [ "$(ENABLE_SOURCE_ARCHIVE)" = "y" ] && [ -n "$($1_SRC_PATH)" ]; then \
		mkdir -p $(SOURCE_ARCHIVE_PATH)/$($1_SRC_PATH); \
		rsync -aL --delete \
			--exclude='.git' \
			--exclude='*.o' --exclude='*.a' --exclude='*.so' --exclude='*.so.*' \
			--exclude='*.lo' --exclude='*.la' \
			--exclude='*.deb' --exclude='*.changes' --exclude='*.buildinfo' --exclude='*.ddeb' \
			--exclude='*.pyc' --exclude='__pycache__/' --exclude='*.egg-info/' \
			--exclude='target/debug/' --exclude='target/release/' \
			--exclude='target/*/build/' --exclude='target/*/deps/' \
			--exclude='*.rlib' --exclude='*.rmeta' \
			--exclude='pkg/' \
			--exclude='build/' \
			--exclude='_build/' \
			--exclude='dist/' \
			--exclude='.tox/' \
			--exclude='.pytest_cache/' \
			--exclude='*.egg/' \
			--exclude='debian/tmp/' \
			--exclude='debian/.debhelper/' \
			--exclude='debian/debhelper-build-stamp' \
			--exclude='debian/files' \
			--exclude='debian/*.substvars' \
			--exclude='debian/*.log' \
			--exclude='debian/*.debhelper' --exclude='debian/*.debhelper.log' \
			--filter='exclude debian/*/DEBIAN/' \
			--filter='exclude debian/*/usr/' \
			--filter='exclude debian/*/lib/' \
			--filter='exclude debian/*/etc/' \
			--filter='exclude debian/*/var/' \
			--exclude='config.log' --exclude='config.status' \
			--exclude='stamp-h*' --exclude='autom4te.cache/' \
			--exclude='generated/' \
			$($1_SRC_PATH)/ $(SOURCE_ARCHIVE_PATH)/$($1_SRC_PATH)/ || true; \
	fi
endef

$(addprefix $(DEBS_PATH)/, $(SONIC_MAKE_DEBS)) : $(DEBS_PATH)/% : .platform $$(addsuffix -install,$$(addprefix $(DEBS_PATH)/,$$($$*_DEPENDS))) \
			$$(addsuffix -install,$$(addprefix $(PYTHON_WHEELS_PATH)/,$$($$*_WHEEL_DEPENDS))) \
			$$(addprefix $(DEBS_PATH)/,$$($$*_AFTER)) \
			$$(addprefix $(FILES_PATH)/,$$($$*_FILES)) \
			$$(addprefix $(PHONY_PATH)/,$$($$*_PHONIES)) \
			$(call dpkg_depend,$(DEBS_PATH)/%.dep)
	$(HEADER)

	# Load the target deb from DPKG cache
	$(call LOAD_CACHE,$*,$@)

	# Skip building the target if it is already loaded from cache
	if [ -z '$($*_CACHE_LOADED)' ] ; then

		# Remove target to force rebuild
		rm -f $(addprefix $(DEBS_PATH)/, $* $($*_DERIVED_DEBS) $($*_EXTRA_DEBS))
		# Apply series of patches if exist
		if [ -f $($*_SRC_PATH).patch/series ]; then pushd $($*_SRC_PATH) && ( quilt pop -a -f 1>/dev/null 2>&1 || true ) && QUILT_PATCHES=../$(notdir $($*_SRC_PATH)).patch quilt push -a; popd; fi $(LOG)
		# Build project and take package
		$(SETUP_OVERLAYFS_FOR_DPKG_ADMINDIR)
		$(CCACHE_ENV) $(ANT_DEB_CONFIG) $(CROSS_COMPILE_FLAGS) make -j$(SONIC_CONFIG_MAKE_JOBS) DEST=$(shell pwd)/$(DEBS_PATH) -C $($*_SRC_PATH) $(shell pwd)/$(DEBS_PATH)/$* $(LOG)
		# Archive patched source for static analysis (patches still applied)
		$(call ARCHIVE_PATCHED_SOURCE,$*)
		# Clean up
		if [ -f $($*_SRC_PATH).patch/series ]; then pushd $($*_SRC_PATH) && quilt pop -a -f; [ -d .pc ] && rm -rf .pc; popd; fi $(LOG)

		# Save the target deb into DPKG cache
		$(call SAVE_CACHE,$*,$@)

	fi

	# Uninstall unneeded build dependency
	$(call UNINSTALL_DEBS,$($*_UNINSTALLS))

	# Emit SBOM fragment next to the .deb (no-op when ENABLE_SBOM != y).
	$(call sbom_emit_fragment,$(DEBS_PATH)/$*,MAKE_DEB,$($*_SRC_PATH),,$($*_DEPENDS),$($*_RDEPENDS),)
	$(call sbom_emit_companions,$*)

	$(FOOTER)

SONIC_TARGET_LIST += $(addprefix $(DEBS_PATH)/, $(SONIC_MAKE_DEBS))


# Build project with dpkg-buildpackage
# Add new package for build:
#     SOME_NEW_DEB = some_new_deb.deb
#     $(SOME_NEW_DEB)_SRC_PATH = $(SRC_PATH)/project_name
#     $(SOME_NEW_DEB)_DEPENDS = $(SOME_OTHER_DEB1) $(SOME_OTHER_DEB2) ...
#     $(SOME_NEW_DEB)_PHONIES = $(SOME_PHONY_NAME) ...
#     SONIC_DPKG_DEBS += $(SOME_NEW_DEB)
$(addprefix $(DEBS_PATH)/, $(SONIC_DPKG_DEBS)) : $(DEBS_PATH)/% : .platform $$(addsuffix -install,$$(addprefix $(PYTHON_WHEELS_PATH)/,$$($$*_WHEEL_DEPENDS))) $$(addsuffix -install,$$(addprefix $(DEBS_PATH)/,$$($$*_DEPENDS))) \
			$$(addprefix $(DEBS_PATH)/,$$($$*_AFTER)) \
			$$(addprefix $(FILES_PATH)/,$$($$*_AFTER_FILES)) \
			$$(addprefix $(PHONY_PATH)/,$$($$*_PHONIES)) \
			$(call dpkg_depend,$(DEBS_PATH)/%.dep )
	$(HEADER)

	# Load the target deb from DPKG cache
	$(call LOAD_CACHE,$*,$@)

	# Skip building the target if it is already loaded from cache
	if [ -z '$($*_CACHE_LOADED)' ] ; then

		# Remove old build logs if they exist
		rm -f $($*_SRC_PATH)/debian/*.debhelper.log
		# Apply series of patches if exist
		if [ -f $($*_SRC_PATH).patch/series ]; then pushd $($*_SRC_PATH) && ( quilt pop -a -f 1>/dev/null 2>&1 || true ) && QUILT_PATCHES=../$(notdir $($*_SRC_PATH)).patch quilt push -a; popd; fi $(LOG)
		# Build project
		pushd $($*_SRC_PATH) $(LOG_SIMPLE)
		if [ -f ./autogen.sh ]; then ./autogen.sh $(LOG); fi
		$(SETUP_OVERLAYFS_FOR_DPKG_ADMINDIR)
		$(if $($*_DPKG_TARGET),
			${$*_BUILD_ENV} $(CCACHE_ENV) DEB_BUILD_OPTIONS="${DEB_BUILD_OPTIONS} ${$*_DEB_BUILD_OPTIONS}" DEB_BUILD_PROFILES="${$*_DEB_BUILD_PROFILES}" $(ANT_DEB_CONFIG) $(CROSS_COMPILE_FLAGS) timeout --preserve-status -s 9 -k 10 $(BUILD_PROCESS_TIMEOUT) dpkg-buildpackage -rfakeroot -b $(ANT_DEB_CROSS_OPT) -us -uc -tc -j$(SONIC_CONFIG_MAKE_JOBS) --as-root -T$($*_DPKG_TARGET) --admindir $$mergedir $(LOG),
			${$*_BUILD_ENV} $(CCACHE_ENV) DEB_BUILD_OPTIONS="${DEB_BUILD_OPTIONS} ${$*_DEB_BUILD_OPTIONS}" DEB_BUILD_PROFILES="${$*_DEB_BUILD_PROFILES}" $(ANT_DEB_CONFIG) $(CROSS_COMPILE_FLAGS) timeout --preserve-status -s 9 -k 10 $(BUILD_PROCESS_TIMEOUT) dpkg-buildpackage -rfakeroot -b $(ANT_DEB_CROSS_OPT) -us -uc -tc -j$(SONIC_CONFIG_MAKE_JOBS) --admindir $$mergedir $(LOG)
		)
		popd $(LOG_SIMPLE)
		# Archive patched source for static analysis (patches still applied)
		$(call ARCHIVE_PATCHED_SOURCE,$*)
		# Clean up
		if [ -f $($*_SRC_PATH).patch/series ]; then pushd $($*_SRC_PATH) && quilt pop -a -f; [ -d .pc ] && rm -rf .pc; popd; fi
		# Take built package(s)
		mv -f $(addprefix $($*_SRC_PATH)/../, $* $($*_DERIVED_DEBS) $($*_EXTRA_DEBS)) $(DEBS_PATH) $(LOG)

		# Save the target deb into DPKG cache
		$(call SAVE_CACHE,$*,$@)
	fi

	# Uninstall unneeded build dependency
	$(call UNINSTALL_DEBS,$($*_UNINSTALLS))

	# Emit SBOM fragment next to the .deb (no-op when ENABLE_SBOM != y).
	$(call sbom_emit_fragment,$(DEBS_PATH)/$*,DPKG_DEB,$($*_SRC_PATH),,$($*_DEPENDS),$($*_RDEPENDS),)
	$(call sbom_emit_companions,$*)

	$(FOOTER)

SONIC_TARGET_LIST += $(addprefix $(DEBS_PATH)/, $(SONIC_DPKG_DEBS))

# Rules for derived debian packages (dev, dbg, etc.)
# All noise takes place in main deb recipe, so we are just telling that
# we depend on it and move our deb to other targets
# Add new dev package:
#     $(eval $(call add_derived_package,$(ORIGINAL_DEB),derived_deb_file.deb))
$(addprefix $(DEBS_PATH)/, $(SONIC_DERIVED_DEBS)) : $(DEBS_PATH)/% : .platform $$(addprefix $(DEBS_PATH)/,$$($$*_DEPENDS))
	$(HEADER)
	# All noise takes place in main deb recipe, so we are just telling that
	# we depend on it
	# Put newer timestamp
	[ -f $@ ] && touch $@
	# Emit SBOM fragment (references parent's bom-ref).
	$(call sbom_emit_fragment,$(DEBS_PATH)/$*,DERIVED_DEB,$($*_SRC_PATH),,$($*_DEPENDS),$($*_RDEPENDS),$($*_MAIN_DEB))
	$(FOOTER)

SONIC_TARGET_LIST += $(addprefix $(DEBS_PATH)/, $(SONIC_DERIVED_DEBS))

# Rules for extra debian packages
# All noise takes place in main deb recipe, so we are just telling that
# we need to build the main deb and move our deb to other targets
# Add new dev package:
#     $(eval $(call add_extra_package,$(ORIGINAL_DEB),extra_deb_file.deb))
$(addprefix $(DEBS_PATH)/, $(SONIC_EXTRA_DEBS)) : $(DEBS_PATH)/% : .platform $$(addprefix $(DEBS_PATH)/,$$($$*_MAIN_DEB))
	$(HEADER)
	# All noise takes place in main deb recipe, so we are just telling that
	# we depend on it
	# Put newer timestamp
	[ -f $@ ] && touch $@
	# Emit SBOM fragment (references parent's bom-ref).
	$(call sbom_emit_fragment,$(DEBS_PATH)/$*,EXTRA_DEB,$($*_SRC_PATH),,$($*_DEPENDS),$($*_RDEPENDS),$($*_MAIN_DEB))
	$(FOOTER)

SONIC_TARGET_LIST += $(addprefix $(DEBS_PATH)/, $(SONIC_EXTRA_DEBS))

# Targets for installing debian packages prior to build one that depends on them
SONIC_INSTALL_DEBS = $(addsuffix -install,$(addprefix $(DEBS_PATH)/, \
			$(SONIC_ONLINE_DEBS) \
			$(SONIC_COPY_DEBS) \
			$(SONIC_MAKE_DEBS) \
			$(SONIC_DPKG_DEBS) \
			$(SONIC_PYTHON_STDEB_DEBS) \
			$(SONIC_DERIVED_DEBS) \
			$(SONIC_EXTRA_DEBS) $(SONIC_BAZEL_KERNEL_DEBS)))
$(SONIC_INSTALL_DEBS) : $(DEBS_PATH)/%-install : .platform $$(addsuffix -install,$$(addprefix $(DEBS_PATH)/,$$($$*_DEPENDS))) $$(addsuffix -install,$$(addprefix $(PYTHON_WHEELS_PATH)/,$$($$*_WHEEL_DEPENDS))) $$(addprefix $(PHONY_PATH)/,$$($$*_PHONIES)) $(DEBS_PATH)/$$*
	$(HEADER)
	[ -f $(DEBS_PATH)/$* ] || { echo $(DEBS_PATH)/$* does not exist $(LOG) && false $(LOG) }
	# Serialize dpkg install and re-check CONFLICT_DEBS under dpkg_lock. The prior
	# pre-lock wait had a TOCTOU race: a parallel -install (e.g. swss installing
	# libsaivs-dev) could land between the wait and flock, causing dpkg overwrite
	# failures for vendor SAI vs libsaivs-dev on parallel builds.
	# Conflict is signaled with a marker file, not dpkg's exit 2 (fatal error).
	while true; do \
		rm -f $(DEBS_PATH)/$*.dpkg_conflict; \
		flock $(DEBS_PATH)/dpkg_lock.lk bash -c '\
			$(foreach deb, $($*_CONFLICT_DEBS), \
				if dpkg -s $(firstword $(subst _, ,$(basename $(deb)))) 2>/dev/null | grep -Fqx "Version: $(word 2, $(subst _, ,$(basename $(deb))))" && \
				   dpkg -s $(firstword $(subst _, ,$(basename $(deb)))) 2>/dev/null | grep -Eq "^Status: [^ ]+ [^ ]+ (installed|unpacked|half-installed|half-configured|triggers-pending|triggers-awaited)"; then \
					touch $(DEBS_PATH)/$*.dpkg_conflict && exit 0; \
					exit 1; \
				fi; \
			) \
			$(if $(filter y,$(CROSS_BUILD_ENVIRON)),\
			sudo DEBIAN_FRONTEND=noninteractive $($*_DEB_INSTALL_OPTS) dpkg -i $(if $(findstring $(LINUX_HEADERS),$*),--force-depends) $(DEBS_PATH)/$* && \
			rm -rf tmp && mkdir tmp && dpkg -x $(DEBS_PATH)/$* tmp && \
			(sudo cp -rf tmp/usr/lib/python2*/dist-packages/* $(VIRTENV_LIB_CROSS_PYTHON2)/python2*/site-packages/ 2>/dev/null || true) && \
			(sudo cp -rf tmp/usr/lib/python3/dist-packages/* $(VIRTENV_LIB_CROSS_PYTHON3)/python3.*/site-packages/ 2>/dev/null || true),\
			sudo DEBIAN_FRONTEND=noninteractive $($*_DEB_INSTALL_OPTS) dpkg -i $(DEBS_PATH)/$* \
			) \
		'; \
		rc=$$?; \
		if [ -f $(DEBS_PATH)/$*.dpkg_conflict ]; then \
			rm -f $(DEBS_PATH)/$*.dpkg_conflict; \
			echo "waiting for conflicting packages to be uninstalled before installing $*" $(LOG); \
			sleep 1; \
			continue; \
		fi; \
		if [ $$rc -eq 0 ]; then break; fi; \
		exit $$rc; \
	done $(LOG)
	$(FOOTER)


###############################################################################
## Python packages
###############################################################################

# Build project with python setup.py --command-packages=stdeb.command
# Add new package for build:
#     SOME_NEW_DEB = some_new_deb.deb
#     $(SOME_NEW_DEB)_SRC_PATH = $(SRC_PATH)/project_name
#     $(SOME_NEW_DEB)_DEPENDS = $(SOME_OTHER_DEB1) $(SOME_OTHER_DEB2) ...
#     $(SOME_NEW_DEB)_PHONIES += $(SOME_PHONY_NAME)
#     SONIC_PYTHON_STDEB_DEBS += $(SOME_NEW_DEB)
$(addprefix $(PYTHON_DEBS_PATH)/, $(SONIC_PYTHON_STDEB_DEBS)) : $(PYTHON_DEBS_PATH)/% : .platform \
		$$(addsuffix -install,$$(addprefix $(DEBS_PATH)/,$$($$*_DEBS_DEPENDS))) \
		$$(addsuffix -install,$$(addprefix $(PYTHON_DEBS_PATH)/,$$($$*_DEPENDS))) \
		$$(addsuffix -install,$$(addprefix $(PYTHON_WHEELS_PATH)/,$$($$*_WHEEL_DEPENDS))) \
		$$(addprefix $(PHONY_PATH)/,$$($$*_PHONIES)) \
		$(call dpkg_depend,$(PYTHON_DEBS_PATH)/%.dep)

	$(HEADER)

	# Load the target deb from DPKG cache
	$(call LOAD_CACHE,$*,$@)

	# Skip building the target if it is already loaded from cache
	if [ -z '$($*_CACHE_LOADED)' ] ; then

		# Apply series of patches if exist
		if [ -f $($*_SRC_PATH).patch/series ]; then pushd $($*_SRC_PATH) && ( quilt pop -a -f 1>/dev/null 2>&1 || true ) && QUILT_PATCHES=../$(notdir $($*_SRC_PATH)).patch quilt push -a; popd; fi $(LOG)
		# Build project
		pushd $($*_SRC_PATH) $(LOG_SIMPLE)
		rm -rf deb_dist/* $(LOG)
		python setup.py --command-packages=stdeb.command bdist_deb $(LOG)
		popd $(LOG_SIMPLE)
		# Archive patched source for static analysis (patches still applied)
		$(call ARCHIVE_PATCHED_SOURCE,$*)
		# Clean up
		if [ -f $($*_SRC_PATH).patch/series ]; then pushd $($*_SRC_PATH) && quilt pop -a -f; [ -d .pc ] && rm -rf .pc; popd; fi $(LOG)
		# Take built package(s)
		mv -f $(addprefix $($*_SRC_PATH)/deb_dist/, $* $($*_DERIVED_DEBS)) $(PYTHON_DEBS_PATH) $(LOG)

		# Save the target deb into DPKG cache
		$(call SAVE_CACHE,$*,$@)
	fi

	# Emit SBOM fragment for the stdeb-built python deb.
	$(call sbom_emit_fragment,$(PYTHON_DEBS_PATH)/$*,PYTHON_STDEB,$($*_SRC_PATH),,$($*_DEPENDS),$($*_RDEPENDS),)
	$(FOOTER)

SONIC_TARGET_LIST += $(addprefix $(PYTHON_DEBS_PATH)/, $(SONIC_PYTHON_STDEB_DEBS))

# Build project using python setup.py bdist_wheel
# Projects that generate python wheels
# Add new package for build:
#     SOME_NEW_WHL = some_new_whl.whl
#     $(SOME_NEW_WHL)_SRC_PATH = $(SRC_PATH)/project_name
#     $(SOME_NEW_WHL)_PYTHON_VERSION = 2 (or 3)
#     $(SOME_NEW_WHL)_DEPENDS = $(SOME_OTHER_WHL1) $(SOME_OTHER_WHL2) ...
#     $(SOME_NEW_WHL)_PHONIES = $(SOME_PHONY_NAME) ...
#     SONIC_PYTHON_WHEELS += $(SOME_NEW_WHL)
$(addprefix $(PYTHON_WHEELS_PATH)/, $(SONIC_PYTHON_WHEELS)) : $(PYTHON_WHEELS_PATH)/% : .platform $$(addsuffix -install,$$(addprefix $(PYTHON_WHEELS_PATH)/,$$($$*_DEPENDS))) $$(addprefix $(PHONY_PATH)/,$$($$*_PHONIES)) \
			$(call dpkg_depend,$(PYTHON_WHEELS_PATH)/%.dep) \
			$$(addsuffix -install,$$(addprefix $(DEBS_PATH)/,$$($$*_DEBS_DEPENDS)))
	$(HEADER)

	# Load the target deb from DPKG cache
	$(call LOAD_CACHE,$*,$@)

	# Skip building the target if it is already loaded from cache
	if [ -z '$($*_CACHE_LOADED)' ] ; then

		pushd $($*_SRC_PATH) $(LOG_SIMPLE)
		# apply series of patches if exist
		if [ -f ../$(notdir $($*_SRC_PATH)).patch/series ]; then ( quilt pop -a -f 1>/dev/null 2>&1 || true ) && QUILT_PATCHES=../$(notdir $($*_SRC_PATH)).patch quilt push -a; fi $(LOG)
ifneq ($(CROSS_BUILD_ENVIRON),y)
		# Use pip instead of later setup.py to install dependencies into user home, but uninstall self
		{ pip$($*_PYTHON_VERSION) install . &&
		NAME=$$(python$($*_PYTHON_VERSION) -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['name'])" 2>/dev/null \
		  || python$($*_PYTHON_VERSION) setup.py --name | tail -n 1) && \
		pip$($*_PYTHON_VERSION) uninstall --yes "$$NAME"; } $(LOG)
ifneq ($(filter bookworm trixie,$(BLDENV)),)
		{ \
		echo "Building Wheels package $@"; \
		if case "$@" in *trixie*sonic_chassisd*) true;; *) false;; esac; then \
		    echo "Skipping tests for sonic_chassisd on trixie ($@)"; \
		elif [ ! "$($*_TEST)" = "n" ] && [ ! "$(BUILD_SKIP_TEST)" = "y" ]; then \
		    pip$($*_PYTHON_VERSION) install ".[testing]" && \
		    NAME=$$(python$($*_PYTHON_VERSION) -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['name'])" 2>/dev/null \
		      || python$($*_PYTHON_VERSION) setup.py --name | tail -n 1) && \
		    pip$($*_PYTHON_VERSION) uninstall --yes "$$NAME" && \
		    timeout --preserve-status -s 9 -k 10 $(BUILD_PROCESS_TIMEOUT) python$($*_PYTHON_VERSION) -m pytest; \
		fi; } $(LOG)
		python$($*_PYTHON_VERSION) -m build -n $(LOG)
else
		if [ ! "$($*_TEST)" = "n" ] && [ ! "$(BUILD_SKIP_TEST)" = "y" ]; then timeout --preserve-status -s 9 -k 10 $(BUILD_PROCESS_TIMEOUT) python$($*_PYTHON_VERSION) setup.py test $(LOG); fi
		python$($*_PYTHON_VERSION) setup.py bdist_wheel $(LOG)
endif
else
		{
			export PATH=$(VIRTENV_BIN_CROSS_PYTHON$($*_PYTHON_VERSION)):${PATH}
			python$($*_PYTHON_VERSION) setup.py build $(LOG)
			if [ ! "$($*_TEST)" = "n" ] && [ ! "$(BUILD_SKIP_TEST)" = "y" ]; then timeout --preserve-status -s 9 -k 10 $(BUILD_PROCESS_TIMEOUT) python$($*_PYTHON_VERSION) setup.py test $(LOG); fi
			python$($*_PYTHON_VERSION) setup.py bdist_wheel $(LOG)
		}
endif
		# Archive patched source for static analysis (patches still applied)
		popd $(LOG_SIMPLE)
		$(call ARCHIVE_PATCHED_SOURCE,$*)
		pushd $($*_SRC_PATH) $(LOG_SIMPLE)
		# clean up
		if [ -f ../$(notdir $($*_SRC_PATH)).patch/series ]; then quilt pop -a -f; [ -d .pc ] && rm -rf .pc; fi $(LOG)
		popd $(LOG_SIMPLE)
		mv -f $($*_SRC_PATH)/dist/$* $(PYTHON_WHEELS_PATH) $(LOG)

		# Save the target deb into DPKG cache
		$(call SAVE_CACHE,$*,$@)
	fi

	# Uninstall unneeded build dependency
	$(call UNINSTALL_DEBS,$($*_UNINSTALLS))

	# Emit SBOM fragment for the built python wheel.
	$(call sbom_emit_fragment,$(PYTHON_WHEELS_PATH)/$*,PYTHON_WHEEL,$($*_SRC_PATH),,$($*_DEPENDS),$($*_RDEPENDS),)

	$(FOOTER)

SONIC_TARGET_LIST += $(addprefix $(PYTHON_WHEELS_PATH)/, $(SONIC_PYTHON_WHEELS))

# Targets for installing python wheels.
# Autogenerated
SONIC_INSTALL_WHEELS = $(addsuffix -install, $(addprefix $(PYTHON_WHEELS_PATH)/, $(SONIC_PYTHON_WHEELS)))
$(SONIC_INSTALL_WHEELS) : $(PYTHON_WHEELS_PATH)/%-install : .platform $$(addsuffix -install,$$(addprefix $(PYTHON_WHEELS_PATH)/,$$($$*_DEPENDS))) $$(addsuffix -install,$$(addprefix $(DEBS_PATH)/,$$($$*_DEBS_DEPENDS))) $(PYTHON_WHEELS_PATH)/$$*
	$(HEADER)
	[ -f $(PYTHON_WHEELS_PATH)/$* ] || { echo $(PYTHON_WHEELS_PATH)/$* does not exist $(LOG) && exit 1; }
	# Use flock for serialized pip install - eliminates busy-wait polling from the
	# previous mkdir lock. Waiters block in the kernel until the lock is released.
ifneq ($(CROSS_BUILD_ENVIRON),y)
	flock $(PYTHON_WHEELS_PATH)/pip_lock.lk sudo -E SKIP_BUILD_HOOK=Y pip$($*_PYTHON_VERSION) install $(PYTHON_WHEELS_PATH)/$* $(LOG)
else
	# Link python script and data expected location to the cross python virtual env installation locations
	flock $(PYTHON_WHEELS_PATH)/pip_lock.lk bash -c '\
		PATH=$(VIRTENV_BIN_CROSS_PYTHON$($*_PYTHON_VERSION)):$${PATH} sudo -E $(VIRTENV_BIN_CROSS_PYTHON$($*_PYTHON_VERSION))/pip$($*_PYTHON_VERSION) install $(PYTHON_WHEELS_PATH)/$* $(LOG) && \
		$(if $(findstring $(SONIC_CONFIG_ENGINE_PY3),$*),(sudo ln -s $(VIRTENV_BIN_CROSS_PYTHON$($*_PYTHON_VERSION))/sonic-cfggen /usr/local/bin/sonic-cfggen 2>/dev/null || true), true ) && \
		$(if $(findstring $(SONIC_YANG_MODELS_PY3),$*),(sudo ln -s $(VIRTENV_BASE_CROSS_PYTHON3)/yang-models /usr/local/yang-models 2>/dev/null || true), true ) \
	'
endif
	$(FOOTER)

###############################################################################
## Docker images related targets
###############################################################################

# start docker daemon
docker-start :
	$(Q)sudo sed -i 's/--storage-driver=vfs/--storage-driver=$(SONIC_SLAVE_DOCKER_DRIVER)/' /etc/default/docker
	$(Q)sudo sed -i -e '/http_proxy/d' -e '/https_proxy/d' /etc/default/docker
	$(Q)sudo bash -c "{ echo \"export http_proxy=$$http_proxy\"; \
	            echo \"export https_proxy=$$https_proxy\"; \
	            echo \"export no_proxy=$$no_proxy\"; } >> /etc/default/docker"
	$(Q)if [ x$(SONIC_CONFIG_USE_NATIVE_DOCKERD_FOR_BUILD) = x"y" ]; then \
		test -S /var/run/docker.sock && sudo docker ps &> /dev/null || ./scripts/wait_for_docker.sh 60; \
	else \
		sudo service docker status &> /dev/null || ( sudo service docker start &> /dev/null && ./scripts/wait_for_docker.sh 60 ); \
	fi

# targets for building simple docker images that do not depend on any debian packages
$(addprefix $(TARGET_PATH)/, $(SONIC_SIMPLE_DOCKER_IMAGES)) : $(TARGET_PATH)/%.gz : .platform docker-start $$(addsuffix -load,$$(addprefix $(TARGET_PATH)/,$$($$*.gz_LOAD_DOCKERS)))
	$(HEADER)
	# Apply series of patches if exist
	if [ -f $($*.gz_PATH).patch/series ]; then pushd $($*.gz_PATH) && ( quilt pop -a -f 1>/dev/null 2>&1 || true ) && QUILT_PATCHES=../$(notdir $($*.gz_PATH)).patch quilt push -a; popd; fi $(LOG)
	# Prepare docker build info
	SONIC_ENFORCE_VERSIONS=$(SONIC_ENFORCE_VERSIONS) \
	TRUSTED_GPG_URLS=$(TRUSTED_GPG_URLS) \
	SONIC_VERSION_CACHE=$(SONIC_VERSION_CACHE) \
	DBGOPT='$(DBGOPT)' \
	ENABLE_SBOM=$(ENABLE_SBOM) \
	scripts/prepare_docker_buildinfo.sh $* $($*.gz_PATH)/Dockerfile $(CONFIGURED_ARCH) $(TARGET_DOCKERFILE)/Dockerfile.buildinfo $(LOG)
	docker info $(LOG)
	$(DOCKER_BUILD) $(DOCKER_NO_CACHE_FLAG) $(DOCKER_BUILD_OPTS) \
		--build-arg http_proxy=$(HTTP_PROXY) \
		--build-arg https_proxy=$(HTTPS_PROXY) \
		--build-arg no_proxy=$(NO_PROXY) \
		--build-arg user=$(USER) \
		--build-arg uid=$(UID) \
		--build-arg guid=$(GUID) \
		--build-arg docker_container_name=$($*.gz_CONTAINER_NAME) \
		--build-arg ENABLE_SBOM=$(ENABLE_SBOM) \
		--label Tag=$(SONIC_IMAGE_VERSION) \
		-f $(TARGET_DOCKERFILE)/Dockerfile.buildinfo \
		-t $(DOCKER_IMAGE_REF) $($*.gz_PATH) $(LOG)

	if [ x$(SONIC_CONFIG_USE_NATIVE_DOCKERD_FOR_BUILD) == x"y" ]; then docker tag $(DOCKER_IMAGE_REF) $*; fi
	SONIC_VERSION_CACHE=$(SONIC_VERSION_CACHE) ARCH=${CONFIGURED_ARCH} \
		DBGOPT='$(DBGOPT)' \
		scripts/collect_docker_version_files.sh $* $(TARGET_PATH) $(DOCKER_IMAGE_REF) $($*.gz_PATH) $(LOG)

	$(call docker-image-save,$*,$@)

	# Clean up
	if [ -f $($*.gz_PATH).patch/series ]; then pushd $($*.gz_PATH) && quilt pop -a -f; [ -d .pc ] && rm -rf .pc; popd; fi
	$(FOOTER)

SONIC_TARGET_LIST += $(addprefix $(TARGET_PATH)/, $(SONIC_SIMPLE_DOCKER_IMAGES))

DOCKER_IMAGES_FOR_INSTALLERS := $(sort $(foreach installer,$(SONIC_INSTALLERS),$($(installer)_DOCKERS)))

$(foreach DOCKER_IMAGE,$(SONIC_BULLSEYE_DOCKERS), $(eval $(DOCKER_IMAGE)_DEBS_PATH := $(BULLSEYE_DEBS_PATH)))
$(foreach DOCKER_IMAGE,$(SONIC_BULLSEYE_DOCKERS), $(eval $(DOCKER_IMAGE)_FILES_PATH := $(BULLSEYE_FILES_PATH)))
$(foreach DOCKER_IMAGE,$(SONIC_BULLSEYE_DBG_DOCKERS), $(eval $(DOCKER_IMAGE)_DEBS_PATH := $(BULLSEYE_DEBS_PATH)))
$(foreach DOCKER_IMAGE,$(SONIC_BULLSEYE_DBG_DOCKERS), $(eval $(DOCKER_IMAGE)_FILES_PATH := $(BULLSEYE_FILES_PATH)))
$(foreach DOCKER_IMAGE,$(SONIC_BOOKWORM_DOCKERS), $(eval $(DOCKER_IMAGE)_DEBS_PATH := $(BOOKWORM_DEBS_PATH)))
$(foreach DOCKER_IMAGE,$(SONIC_BOOKWORM_DOCKERS), $(eval $(DOCKER_IMAGE)_FILES_PATH := $(BOOKWORM_FILES_PATH)))
$(foreach DOCKER_IMAGE,$(SONIC_BOOKWORM_DBG_DOCKERS), $(eval $(DOCKER_IMAGE)_DEBS_PATH := $(BOOKWORM_DEBS_PATH)))
$(foreach DOCKER_IMAGE,$(SONIC_BOOKWORM_DBG_DOCKERS), $(eval $(DOCKER_IMAGE)_FILES_PATH := $(BOOKWORM_FILES_PATH)))

ifeq ($(BLDENV),bullseye)
	DOCKER_IMAGES := $(SONIC_BULLSEYE_DOCKERS)
	DOCKER_DBG_IMAGES := $(SONIC_BULLSEYE_DBG_DOCKERS)
	BULLSEYE_DOCKER_IMAGES = $(filter $(SONIC_BULLSEYE_DOCKERS),$(DOCKER_IMAGES_FOR_INSTALLERS) $(EXTRA_DOCKER_TARGETS) $(SONIC_PACKAGES_LOCAL))
	BULLSEYE_DBG_DOCKER_IMAGES = $(filter $(SONIC_BULLSEYE_DBG_DOCKERS),$(DOCKER_IMAGES_FOR_INSTALLERS) $(EXTRA_DOCKER_TARGETS) $(SONIC_PACKAGES_LOCAL))
else
ifeq ($(BLDENV),bookworm)
	DOCKER_IMAGES := $(SONIC_BOOKWORM_DOCKERS)
	DOCKER_DBG_IMAGES := $(SONIC_BOOKWORM_DBG_DOCKERS)
	BOOKWORM_DOCKER_IMAGES = $(filter $(SONIC_BOOKWORM_DOCKERS),$(DOCKER_IMAGES_FOR_INSTALLERS) $(EXTRA_DOCKER_TARGETS) $(SONIC_PACKAGES_LOCAL))
	BOOKWORM_DBG_DOCKER_IMAGES = $(filter $(SONIC_BOOKWORM_DBG_DOCKERS),$(DOCKER_IMAGES_FOR_INSTALLERS) $(EXTRA_DOCKER_TARGETS) $(SONIC_PACKAGES_LOCAL))
else
	DOCKER_IMAGES = $(filter-out $(SONIC_BULLSEYE_DOCKERS) $(SONIC_BOOKWORM_DOCKERS),$(SONIC_DOCKER_IMAGES))
	DOCKER_DBG_IMAGES = $(filter-out $(SONIC_BULLSEYE_DBG_DOCKERS) $(SONIC_BOOKWORM_DBG_DOCKERS), $(SONIC_DOCKER_DBG_IMAGES))
endif
endif

# A docker opts into the Bazel build by joining the SONIC_BAZEL_DOCKER_IMAGES
# target group, and declaring how ready it is via $(DOCKER_FOO)_BAZEL_READINESS.
BAZEL_READINESS_LEVELS := experimental stable

# Ensure that `BAZEL_MIN_READINESS` is set to a valid filter
BAZEL_READINESS_FILTERS := bazel_disabled $(BAZEL_READINESS_LEVELS)
ifeq ($(filter $(BAZEL_MIN_READINESS),$(BAZEL_READINESS_FILTERS)),)
$(error BAZEL_MIN_READINESS="$(BAZEL_MIN_READINESS)" is not a readiness value. Expected one of: $(BAZEL_READINESS_FILTERS))
endif

ifneq ($(filter-out bazel_disabled,$(BAZEL_MIN_READINESS)),)
ifneq ($(BLDENV),trixie)
$(error BAZEL_MIN_READINESS=$(BAZEL_MIN_READINESS) requires a trixie slave, but this slave is $(BLDENV). Set BAZEL_MIN_READINESS=bazel_disabled, or build trixie only)
endif
endif

BAZEL_ACCEPTED_READINESS_bazel_disabled :=
BAZEL_ACCEPTED_READINESS_experimental := experimental stable
BAZEL_ACCEPTED_READINESS_stable := stable
BAZEL_ACCEPTED_READINESS := $(BAZEL_ACCEPTED_READINESS_$(BAZEL_MIN_READINESS))

# `SONIC_BAZEL_DOCKER_IMAGES` is the target group recipes register into.
# It marks the dockers that *can* be built with Bazel.
# It is narrowed below to the ones that actually will be, based on the `BAZEL_MIN_READINESS` filter.
# Buildimage owners register explicit labels only for configurations they support.
# Other registrations use the community readiness and conventional target name.
profile_bazel_images := $(foreach image,$(SONIC_BAZEL_DOCKER_IMAGES),$(if $($(image)_BAZEL_TARGET),$(image)))
SONIC_BAZEL_CANDIDATE_DOCKER_IMAGES := $(filter-out $(profile_bazel_images),$(SONIC_BAZEL_DOCKER_IMAGES))

# Ensure that every member of the group sets a valid Bazel readiness level.
$(foreach image,$(SONIC_BAZEL_CANDIDATE_DOCKER_IMAGES), \
	$(if $(filter $($(image)_BAZEL_READINESS),$(BAZEL_READINESS_LEVELS)),, \
		$(error $(image)_BAZEL_READINESS="$($(image)_BAZEL_READINESS)" is not a readiness level. Expected one of: $(BAZEL_READINESS_LEVELS))))

# Ensure that nothing sets a readiness level outside the group, where it would silently do nothing.
$(foreach image,$(filter-out $(SONIC_BAZEL_DOCKER_IMAGES),$(SONIC_DOCKER_IMAGES)), \
	$(if $($(image)_BAZEL_READINESS), \
		$(error $(image) sets _BAZEL_READINESS but is not in SONIC_BAZEL_DOCKER_IMAGES)))

# Filter the group down to the dockers that clear the `BAZEL_MIN_READINESS` bar.
readiness_bazel_images := $(strip $(foreach image,$(SONIC_BAZEL_CANDIDATE_DOCKER_IMAGES), \
		$(if $(filter $($(image)_BAZEL_READINESS),$(BAZEL_ACCEPTED_READINESS)),$(image))))

# Make debug images inherit their parent's readiness.
readiness_bazel_debug_images := $(filter $(SONIC_DOCKER_DBG_IMAGES), \
		$(patsubst %.gz,%-$(DBG_IMAGE_MARK).gz,$(readiness_bazel_images)))

# The owner exporter batches only the images whose explicit labels it knows.
SONIC_BAZEL_DOCKER_IMAGES := $(strip $(profile_bazel_images))

# Filter out Bazel-built dockers from general lists.
# Dockers that didn't clear the `BAZEL_MIN_READINESS` bar stay in `DOCKER_IMAGES`.
DOCKER_IMAGES := $(filter-out $(SONIC_BAZEL_DOCKER_IMAGES) $(readiness_bazel_images),$(DOCKER_IMAGES))
DOCKER_DBG_IMAGES := $(filter-out $(SONIC_BAZEL_DBG_DOCKER_IMAGES) $(readiness_bazel_debug_images),$(DOCKER_DBG_IMAGES))

$(foreach IMAGE,$(DOCKER_IMAGES), $(eval $(IMAGE)_DEBS_PATH := $(DEBS_PATH)))
$(foreach IMAGE,$(DOCKER_IMAGES), $(eval $(IMAGE)_FILES_PATH := $(FILES_PATH)))
$(foreach IMAGE,$(DOCKER_DBG_IMAGES), $(eval $(IMAGE)_DEBS_PATH := $(DEBS_PATH)))
$(foreach IMAGE,$(DOCKER_DBG_IMAGES), $(eval $(IMAGE)_FILES_PATH := $(FILES_PATH)))

# Process _INCLUDE_DOCKER lists: auto-merge feature dockers into target dockers
$(foreach IMAGE,$(SONIC_DOCKER_IMAGES), $(eval $(call process_include_dockers,$(IMAGE))))

# Targets for downloaded docker images
$(addprefix $(TARGET_PATH)/,$(DOWNLOADED_DOCKER_IMAGES)) : $(TARGET_PATH)/%.gz : .platform \
		$$(%.gz_DEP_FILES)
	$(HEADER)

	rm -rf $@ $@.log
	wget "$($*.gz_URL)" -O target/$(DOWNLOADED_DOCKER_IMAGES) $(LOG)

	$(FOOTER)

# Targets for copy docker images
$(addprefix $(TARGET_PATH)/,$(COPY_DOCKER_IMAGES)) : $(TARGET_PATH)/%.gz : .platform \
		$$(%.gz_DEP_FILES)
	$(HEADER)

	rm -rf $@ $@.log
	cp "$($*.gz_PATH)/$*.gz" target/$(COPY_DOCKER_IMAGES) $(LOG)

	$(FOOTER)

# Targets for building docker images
$(addprefix $(TARGET_PATH)/, $(DOCKER_IMAGES)) : $(TARGET_PATH)/%.gz : .platform docker-start \
		$$(addprefix $$($$*.gz_DEBS_PATH)/,$$($$*.gz_DEPENDS)) \
		$$(addprefix $(TARGET_PATH)/,$$($$*.gz_AFTER)) \
		$$(addprefix $$($$*.gz_FILES_PATH)/,$$($$*.gz_FILES)) \
		$$(addprefix $(PYTHON_DEBS_PATH)/,$$($$*.gz_PYTHON_DEBS)) \
		$$(addprefix $(PYTHON_WHEELS_PATH)/,$$($$*.gz_PYTHON_WHEELS)) \
		$$(addsuffix -load,$$(addprefix $(TARGET_PATH)/,$$($$*.gz_LOAD_DOCKERS))) \
		$$(addsuffix -install,$$(addprefix $(PYTHON_WHEELS_PATH)/,$$($$*.gz_INSTALL_PYTHON_WHEELS))) \
		$$(addsuffix -install,$$(addprefix $(DEBS_PATH)/,$$($$*.gz_INSTALL_DEBS))) \
		$$($$*.gz_PATH)/Dockerfile.j2 \
		$(call dpkg_depend,$(TARGET_PATH)/%.gz.dep)
	$(HEADER)

	# Load the target deb from DPKG cache
	$(call LOAD_CACHE,$*.gz,$@)
	$(eval $*_CACHE_LOADED:=$($*.gz_CACHE_LOADED))
	# Skip building the target if it is already loaded from cache
	if [ -z '$($*.gz_CACHE_LOADED)' ] ; then

		# Apply series of patches if exist
		if [ -f $($*.gz_PATH).patch/series ]; then pushd $($*.gz_PATH) && ( quilt pop -a -f 1>/dev/null 2>&1 || true ) && QUILT_PATCHES=../$(notdir $($*.gz_PATH)).patch quilt push -a; popd; fi $(LOG)
		mkdir -p $($*.gz_PATH)/debs $(LOG)
		mkdir -p $($*.gz_PATH)/files $(LOG)
		mkdir -p $($*.gz_PATH)/python-debs $(LOG)
		mkdir -p $($*.gz_PATH)/python-wheels $(LOG)
		mkdir -p $(TARGET_PATH)/vcache/$* $($*.gz_PATH)/vcache $(LOG)
		sudo mount --bind $($*.gz_DEBS_PATH) $($*.gz_PATH)/debs $(LOG)
		sudo mount --bind $($*.gz_FILES_PATH) $($*.gz_PATH)/files $(LOG)
		sudo mount --bind $(PYTHON_DEBS_PATH) $($*.gz_PATH)/python-debs $(LOG)
		sudo mount --bind $(PYTHON_WHEELS_PATH) $($*.gz_PATH)/python-wheels $(LOG)
		# Export variables for j2. Use path for unique variable names, e.g. docker_orchagent_debs
		export include_system_eventd="$(INCLUDE_SYSTEM_EVENTD)"
		export build_reduce_image_size="$(BUILD_REDUCE_IMAGE_SIZE)"
		export enable_frr_tcmalloc="$(ENABLE_FRR_TCMALLOC)"
		export enable_frr_snmp_agent="$(ENABLE_FRR_SNMP_AGENT)"
		export sonic_asic_platform="$(patsubst %-$(CONFIGURED_ARCH),%,$(CONFIGURED_PLATFORM))"
		$(eval export $(subst -,_,$(notdir $($*.gz_PATH)))_debs=$(shell printf "$(subst $(SPACE),\n,$(call expand,$($*.gz_DEPENDS),RDEPENDS))\n" | awk '!a[$$0]++'))
		$(eval export $(subst -,_,$(notdir $($*.gz_PATH)))_pydebs=$(shell printf "$(subst $(SPACE),\n,$(call expand,$($*.gz_PYTHON_DEBS)))\n" | awk '!a[$$0]++'))
		$(eval export $(subst -,_,$(notdir $($*.gz_PATH)))_whls=$(shell printf "$(subst $(SPACE),\n,$(call expand,$($*.gz_PYTHON_WHEELS)))\n" | awk '!a[$$0]++'))
		$(eval export $(subst -,_,$(notdir $($*.gz_PATH)))_dbgs=$(shell printf "$(subst $(SPACE),\n,$(call expand,$($*.gz_DBG_PACKAGES)))\n" | awk '!a[$$0]++'))
		$(eval export $(subst -,_,$(notdir $($*.gz_PATH)))_pkgs=$(shell printf "$(subst $(SPACE),\n,$(call expand,$($*.gz_APT_PACKAGES)))\n" | awk '!a[$$0]++'))
		if [ -d $($*.gz_PATH)/cli-plugin-tests/ ] && [ ! "$(BUILD_SKIP_TEST)" = "y" ]; then pushd $($*.gz_PATH)/cli-plugin-tests; PATH=$(VIRTENV_BIN_CROSS_PYTHON$($(SONIC_UTILITIES_PY3)_PYTHON_VERSION)):${PATH} PYTHONPATH=$(shell realpath $($*.gz_PATH)):${PYTHONPATH} pytest-$($(SONIC_UTILITIES_PY3)_PYTHON_VERSION) -v $(LOG); popd; fi
		# Label docker image with components versions
		$(eval export $(subst -,_,$(notdir $($*.gz_PATH)))_labels=$(foreach label,$(call docker_component_version_labels,$*.gz),--label $(label)))
		python3 scripts/j2_include.py -I $($*.gz_PATH) $($*.gz_J2_INCLUDE_PATHS) $($*.gz_PATH)/Dockerfile.j2 > $($*.gz_PATH)/Dockerfile
		$(call generate_manifest,$*)
		# Prepare docker build info
		BUILD_PACKAGES_URL=$(BUILD_PACKAGES_URL) \
		SONIC_ENFORCE_VERSIONS=$(SONIC_ENFORCE_VERSIONS) \
		TRUSTED_GPG_URLS=$(TRUSTED_GPG_URLS) \
		SONIC_VERSION_CACHE=$(SONIC_VERSION_CACHE) \
		DBGOPT='$(DBGOPT)' \
		ENABLE_SBOM=$(ENABLE_SBOM) \
		scripts/prepare_docker_buildinfo.sh $* $($*.gz_PATH)/Dockerfile $(CONFIGURED_ARCH) $(LOG)
		docker info $(LOG)
		$(DOCKER_BUILD) $(DOCKER_NO_CACHE_FLAG) $(DOCKER_BUILD_OPTS) \
			--build-arg http_proxy=$(HTTP_PROXY) \
			--build-arg https_proxy=$(HTTPS_PROXY) \
			--build-arg no_proxy=$(NO_PROXY) \
			--build-arg user=$(USER) \
			--build-arg uid=$(UID) \
			--build-arg guid=$(GUID) \
			--build-arg docker_container_name=$($*.gz_CONTAINER_NAME) \
			--build-arg frr_user_uid=$(FRR_USER_UID) \
			--build-arg frr_user_gid=$(FRR_USER_GID) \
			--build-arg SONIC_VERSION_CACHE=$(SONIC_VERSION_CACHE) \
			--build-arg SONIC_VERSION_CACHE_SOURCE=$(SONIC_VERSION_CACHE_SOURCE) \
			--build-arg image_version=$(SONIC_IMAGE_VERSION) \
			--build-arg ENABLE_SBOM=$(ENABLE_SBOM) \
			--label com.azure.sonic.manifest="$$(cat $($*.gz_PATH)/manifest.json)" \
			--label Tag=$(SONIC_IMAGE_VERSION) \
		        $($(subst -,_,$(notdir $($*.gz_PATH)))_labels) \
			$($*.gz_BUILD_CONTEXTS) \
			-t $(DOCKER_IMAGE_REF) $($*.gz_PATH) $(LOG)

		if [ x$(SONIC_CONFIG_USE_NATIVE_DOCKERD_FOR_BUILD) == x"y" ]; then docker tag $(DOCKER_IMAGE_REF) $*; fi
		SONIC_VERSION_CACHE=$(SONIC_VERSION_CACHE) ARCH=${CONFIGURED_ARCH}\
			DBGOPT='$(DBGOPT)' \
			scripts/collect_docker_version_files.sh $* $(TARGET_PATH) $(DOCKER_IMAGE_REF) $($*.gz_PATH) $($*.gz_PATH)/Dockerfile $(LOG)
		if [ ! -z $(filter $*.gz,$(SONIC_PACKAGES_LOCAL)) ]; then docker tag $(DOCKER_IMAGE_REF) $*:$(SONIC_IMAGE_VERSION); fi

		$(call docker-image-save,$*,$@)

		# Clean up
		if [ -f $($*.gz_PATH).patch/series ]; then pushd $($*.gz_PATH) && quilt pop -a -f; [ -d .pc ] && rm -rf .pc; popd; fi

		# Save the target deb into DPKG cache
		$(call SAVE_CACHE,$*.gz,$@)
	fi

	$(FOOTER)

SONIC_TARGET_LIST += $(addprefix $(TARGET_PATH)/, $(DOCKER_IMAGES))

# Load the shared container rules after all owners declare their metadata.
include tools/bazel/docker.mk

# When running with Bazel, Make is not aware of changes to sources of containers (e.g. configuration files).
# Therefore, we must always invoke Bazel, so that _it_ can track the source changes.
.PHONY: FORCE_BAZEL
FORCE_BAZEL:

# Targets for building docker images (and debug images) with Bazel.
$(addprefix $(TARGET_PATH)/, $(readiness_bazel_images)) : $(TARGET_PATH)/%.gz : .platform \
		$$(addprefix $(TARGET_PATH)/,$$($$*.gz_BAZEL_BASE)) \
		FORCE_BAZEL
	$(HEADER)
	bazel build //dockers/$*:$*.gz $(LOG)
	out=$$(bazel cquery --output=files //dockers/$*:$*.gz 2>> $(PROJECT_ROOT)/$@.log)
	cmp -s "$$out" $@ || { cp -f "$$out" $@ && chmod +w $@; }
	$(FOOTER)

$(addprefix $(TARGET_PATH)/, $(readiness_bazel_debug_images)) : $(TARGET_PATH)/%-$(DBG_IMAGE_MARK).gz : .platform \
		$$(addprefix $(TARGET_PATH)/,$$($$*.gz_BAZEL_BASE)) \
		FORCE_BAZEL
	$(HEADER)
	bazel build //dockers/$*:$*-$(DBG_IMAGE_MARK).gz $(LOG)
	out=$$(bazel cquery --output=files //dockers/$*:$*-$(DBG_IMAGE_MARK).gz 2>> $(PROJECT_ROOT)/$@.log)
	cmp -s "$$out" $@ || { cp -f "$$out" $@ && chmod +w $@; }
	$(FOOTER)

SONIC_BAZEL_DOCKER_IMAGES += $(readiness_bazel_images)
SONIC_BAZEL_DBG_DOCKER_IMAGES += $(readiness_bazel_debug_images)
SONIC_TARGET_LIST += $(addprefix $(TARGET_PATH)/,$(readiness_bazel_images) $(readiness_bazel_debug_images))

# Targets for building docker debug images
$(addprefix $(TARGET_PATH)/, $(DOCKER_DBG_IMAGES)) : $(TARGET_PATH)/%-$(DBG_IMAGE_MARK).gz : .platform docker-start \
		$$(addprefix $(TARGET_PATH)/,$$($$*.gz_AFTER)) \
		$$(addprefix $(TARGET_PATH)/,$$($$*-$(DBG_IMAGE_MARK).gz_AFTER)) \
		$$(addprefix $$($$*.gz_DEBS_PATH)/,$$($$*.gz_DBG_DEPENDS)) \
		$$(addsuffix -load,$$(addprefix $(TARGET_PATH)/,$$*.gz)) \
		$(call dpkg_depend,$(TARGET_PATH)/%-$(DBG_IMAGE_MARK).gz.dep)
	$(HEADER)

	# Load the target deb from DPKG cache
	$(call LOAD_CACHE,$*-$(DBG_IMAGE_MARK).gz,$@)
	$(eval $*_CACHE_LOADED:=$($*-$(DBG_IMAGE_MARK).gz_CACHE_LOADED))
	# Skip building the target if it is already loaded from cache
	if [ -z '$($*-$(DBG_IMAGE_MARK).gz_CACHE_LOADED)' ] ; then

		mkdir -p $($*.gz_PATH)/debs $(LOG)
		sudo mount --bind $($*.gz_DEBS_PATH) $($*.gz_PATH)/debs $(LOG)
		mkdir -p $(TARGET_PATH)/vcache/$*-dbg $($*.gz_PATH)/vcache $(LOG)
		# Export variables for j2. Use path for unique variable names, e.g. docker_orchagent_debs
		$(eval export $(subst -,_,$(notdir $($*.gz_PATH)))_dbg_debs=$(shell printf "$(subst $(SPACE),\n,$(call expand,$($*.gz_DBG_DEPENDS),RDEPENDS))\n" | awk '!a[$$0]++'))
		$(eval export $(subst -,_,$(notdir $($*.gz_PATH)))_image_dbgs=$(shell printf "$(subst $(SPACE),\n,$(call expand,$($*.gz_DBG_IMAGE_PACKAGES)))\n" | awk '!a[$$0]++'))
		$(eval export $(subst -,_,$(notdir $($*.gz_PATH)))_dbg_pkgs=$(shell printf "$(subst $(SPACE),\n,$(call expand,$($*.gz_DBG_APT_PACKAGES),RDEPENDS))\n" | awk '!a[$$0]++'))
		./build_debug_docker_j2.sh $(DOCKER_IMAGE_REF) $(subst -,_,$(notdir $($*.gz_PATH)))_dbg_debs $(subst -,_,$(notdir $($*.gz_PATH)))_image_dbgs > $($*.gz_PATH)/Dockerfile-dbg.j2
		j2 $($*.gz_PATH)/Dockerfile-dbg.j2 > $($*.gz_PATH)/Dockerfile-dbg
		$(call generate_manifest,$*,dbg)
		# Prepare docker build info
		BUILD_PACKAGES_URL=$(BUILD_PACKAGES_URL) \
		SONIC_ENFORCE_VERSIONS=$(SONIC_ENFORCE_VERSIONS) \
		TRUSTED_GPG_URLS=$(TRUSTED_GPG_URLS) \
		SONIC_VERSION_CACHE=$(SONIC_VERSION_CACHE) \
		DBGOPT='$(DBGOPT)' \
		ENABLE_SBOM=$(ENABLE_SBOM) \
		scripts/prepare_docker_buildinfo.sh $*-dbg $($*.gz_PATH)/Dockerfile-dbg $(CONFIGURED_ARCH) $(LOG)
		docker info $(LOG)
		$(DOCKER_BUILD) \
			$(DOCKER_NO_CACHE_FLAG) $(DOCKER_BUILD_OPTS) \
			--build-arg http_proxy=$(HTTP_PROXY) \
			--build-arg https_proxy=$(HTTPS_PROXY) \
			--build-arg no_proxy=$(NO_PROXY) \
			--build-arg docker_container_name=$($*.gz_CONTAINER_NAME) \
			--build-arg SONIC_VERSION_CACHE=$(SONIC_VERSION_CACHE) \
			--build-arg SONIC_VERSION_CACHE_SOURCE=$(SONIC_VERSION_CACHE_SOURCE) \
			--build-arg ENABLE_SBOM=$(ENABLE_SBOM) \
			--label com.azure.sonic.manifest="$$(cat $($*.gz_PATH)/manifest.json)" \
			--label Tag=$(SONIC_IMAGE_VERSION) \
			--file $($*.gz_PATH)/Dockerfile-dbg \
			-t $(DOCKER_DBG_IMAGE_REF) $($*.gz_PATH) $(LOG)

		if [ x$(SONIC_CONFIG_USE_NATIVE_DOCKERD_FOR_BUILD) == x"y" ]; then docker tag $(DOCKER_IMAGE_REF) $*; fi
		SONIC_VERSION_CACHE=$(SONIC_VERSION_CACHE) ARCH=${CONFIGURED_ARCH}\
			DBGOPT='$(DBGOPT)' \
			scripts/collect_docker_version_files.sh $*-dbg $(TARGET_PATH) $(DOCKER_DBG_IMAGE_REF) $($*.gz_PATH)  $($*.gz_PATH)/Dockerfile-dbg $(LOG)
		if [ ! -z $(filter $*.gz,$(SONIC_PACKAGES_LOCAL)) ]; then docker tag $(DOCKER_IMAGE_REF) $*:$(SONIC_IMAGE_VERSION); fi

		$(call docker-image-save,$*-$(DBG_IMAGE_MARK),$@)

		# Clean up
		@echo "Removing docker image $(DOCKER_IMAGE_REF)" $(LOG)
		docker rmi -f $(DOCKER_IMAGE_REF) &> /dev/null || true
		if [ -f $($*.gz_PATH).patch/series ]; then pushd $($*.gz_PATH) && quilt pop -a -f; [ -d .pc ] && rm -rf .pc; popd; fi

		# Save the target deb into DPKG cache
		$(call SAVE_CACHE,$*-$(DBG_IMAGE_MARK).gz,$@)
	fi

	$(FOOTER)

SONIC_TARGET_LIST += $(addprefix $(TARGET_PATH)/, $(DOCKER_DBG_IMAGES))

DOCKER_LOAD_TARGETS = $(addsuffix -load,$(addprefix $(TARGET_PATH)/, \
		      $(SONIC_SIMPLE_DOCKER_IMAGES) \
		      $(DOWNLOADED_DOCKER_IMAGES) \
		      $(COPY_DOCKER_IMAGES) \
		      $(DOCKER_IMAGES) \
		      $(SONIC_BAZEL_DOCKER_IMAGES) \
		      $(SONIC_BAZEL_DBG_DOCKER_IMAGES) \
		      $(DOCKER_DBG_IMAGES)))

ifeq ($(BLDENV),trixie)
DOCKER_LOAD_TARGETS += $(addsuffix -load,$(addprefix $(TARGET_PATH)/, \
		      $(SONIC_BULLSEYE_DOCKERS) \
		      $(SONIC_BOOKWORM_DOCKERS)))

endif

$(DOCKER_LOAD_TARGETS) :$(TARGET_PATH)/%.gz-load : .platform docker-start $$(TARGET_PATH)/$$*.gz
	$(HEADER)
	$(call docker-image-load,$*)
	$(FOOTER)

BROADCOM_SAI_API_CHECK_IMAGES := docker-syncd-brcm.gz docker-syncd-brcm-legacy-th.gz
BROADCOM_SAI_API_CHECK_TARGETS := $(addsuffix -sai-api-check,$(addprefix $(TARGET_PATH)/,$(BROADCOM_SAI_API_CHECK_IMAGES)))

.PHONY: $(TARGET_PATH)/broadcom-sai-api-version-check $(BROADCOM_SAI_API_CHECK_TARGETS)
$(TARGET_PATH)/broadcom-sai-api-version-check:
	results=$$(mktemp -d)
	trap 'rm -rf "$$results"' EXIT
	status=0
	# Collect results for both binaries, even if an earlier check fails.
	$(MAKE) -f $(firstword $(MAKEFILE_LIST)) --keep-going $(BROADCOM_SAI_API_CHECK_TARGETS) BROADCOM_SAI_API_RESULT_DIR="$$results" || status=$$?
	python3 scripts/check_sai_api_version.py --compare $(foreach image,$(BROADCOM_SAI_API_CHECK_IMAGES),"$$results/$(image).version") || status=$$?
	exit $$status

# Load existing archives directly so this gate cannot silently rebuild a bad cached artifact.
$(BROADCOM_SAI_API_CHECK_TARGETS): $(TARGET_PATH)/%.gz-sai-api-check: docker-start
	$(HEADER)
	test -s "$(TARGET_PATH)/$*.gz" || { echo "Missing required SAI artifact: $*.gz" >&2; exit 1; }
	test -n "$(BROADCOM_SAI_API_RESULT_DIR)" || { echo "Missing SAI result directory" >&2; exit 1; }
	$(call docker-image-load,$*,$(BROADCOM_SAI_API_RESULT_DIR)/$*.gz.version)
	$(FOOTER)

ifeq ($(CONFIGURED_PLATFORM),broadcom)
SONIC_TARGET_LIST += $(TARGET_PATH)/broadcom-sai-api-version-check
endif

###############################################################################
## Installers
###############################################################################

# Revalidate retained source packages without making unchanged images stale.
ifeq ($(BUILD_WITH_BAZEL_WHEN_AVAILABLE),y)
$(addprefix $(TARGET_PATH)/,$(SONIC_RFS_TARGETS) $(SONIC_INSTALLERS)): | bazel-kernel-ensure
endif

# A retained Make target may belong to an earlier checkout. Re-evaluate the
# host's actual input key before using a cached VS SquashFS or its inventory.
ifneq ($(strip $(SONIC_HOSTBASE_CACHE_DIR)),)
.PHONY: check-vs-host-base
$(TARGET_PATH)/sonic-vs.bin__vs__rfs.squashfs: check-vs-host-base
$(TARGET_PATH)/sonic-vs.bin__vs__rfs.squashfs: private vs_host_base_cache := y
endif

vs_rfs_timing = $(filter 1:sonic-vs.bin__vs__rfs.squashfs,$(SONIC_VS_IMAGE_TIMINGS):$*)
vs_rfs_cache_marker = $(if $(and $(if $(vs_host_base_cache),,y),$(vs_rfs_timing),$(call CHECK_WCACHE_ENABLED,$*)),echo '[ vs timing ] [ rootfs-cache-save ] [ $(1) ]' || :)

export SONIC_VS_RFS_HANDOFF_SESSION

$(addprefix $(TARGET_PATH)/, $(SONIC_RFS_TARGETS)) : private export PASSWORD := $(PASSWORD)
$(addprefix $(TARGET_PATH)/, $(SONIC_RFS_TARGETS)) : private export BMC_ROOT_ACCOUNT_DEFAULT_PASSWORD := $(BMC_ROOT_ACCOUNT_DEFAULT_PASSWORD)
$(addprefix $(TARGET_PATH)/, $(SONIC_RFS_TARGETS)) : $(TARGET_PATH)/% : \
        .platform \
        build_debian.sh \
        scripts/installer_rootfs_handoff.py \
        $(SONIC_DEBIAN_EXTENSION_DEPENDS) \
        $(addprefix $(IMAGE_DISTRO_DEBS_PATH)/,$(INITRAMFS_TOOLS) $(LINUX_KERNEL) $(if $(filter y,$(INSTALL_DEBUG_TOOLS)),$(LINUX_KERNEL_DBG))) \
        $(SONIC_BAZEL_KERNEL_INPUTS) \
        $$(addprefix $(TARGET_PATH)/,$$($$*_DEPENDENT_RFS)) \
        $(call dpkg_depend,$(TARGET_PATH)/%.dep)
	$(HEADER)

    # $(call LOAD_CACHE,$*,$@)

	# Skip building the target if it is already loaded from cache
	if [ -n '$(vs_host_base_cache)' ] || [ -z '$($*_CACHE_LOADED)' ] ; then

		# Keep the public timing markers on the original recipe stdout while
		# build_debian.sh sends its normal output through the target log.
		unset SONIC_VS_RFS_TIMING_FD
		if [[ -n "$(vs_rfs_timing)" ]] && exec {SONIC_VS_RFS_TIMING_FD}>&1; then
			export SONIC_VS_RFS_TIMING_FD
			echo '[ vs timing ] [ rootfs-prepare ] [ start ]' || :
		fi
		$(eval installer=$($*_INSTALLER))
		$(eval machine=$($*_MACHINE))

		export debs_path="$(IMAGE_DISTRO_DEBS_PATH)"
		export initramfs_tools="$(IMAGE_DISTRO_DEBS_PATH)/$(INITRAMFS_TOOLS)"
		export linux_kernel="$(IMAGE_DISTRO_DEBS_PATH)/$(LINUX_KERNEL)"
		export kversion="$(KVERSION)"
		export image_type="$($(installer)_IMAGE_TYPE)"
		export sonicadmin_user="$(USERNAME)"
		export sonic_asic_platform="$(patsubst %-$(CONFIGURED_ARCH),%,$(CONFIGURED_PLATFORM))"
		export enable_ram2disk="$(ENABLE_RAM2DISK)"
		export RFS_SPLIT_FIRST_STAGE=y
		export RFS_SPLIT_LAST_STAGE=n

		j2 -f env files/initramfs-tools/union-mount.j2 onie-image.conf > files/initramfs-tools/union-mount
		j2 -f env files/initramfs-tools/arista-convertfs.j2 onie-image.conf > files/initramfs-tools/arista-convertfs

		RFS_SQUASHFS_NAME=$* \
		USERNAME="$(USERNAME)" \
		PASSWORD="$${PASSWORD}" \
		CHANGE_DEFAULT_PASSWORD="$(CHANGE_DEFAULT_PASSWORD)" \
		BMC_NOS_ACCOUNT_USERNAME="$(BMC_NOS_ACCOUNT_USERNAME)" \
		BMC_ROOT_ACCOUNT_DEFAULT_PASSWORD="$${BMC_ROOT_ACCOUNT_DEFAULT_PASSWORD}" \
		TARGET_MACHINE=$(machine) \
		IMAGE_TYPE=$($(installer)_IMAGE_TYPE) \
		TARGET_PATH=$(TARGET_PATH) \
		TRUSTED_GPG_URLS=$(TRUSTED_GPG_URLS) \
		BUILD_PACKAGES_URL=$(BUILD_PACKAGES_URL) \
		DBGOPT='$(DBGOPT)' \
		SONIC_VERSION_CACHE=$(SONIC_VERSION_CACHE) \
		MULTIARCH_QEMU_ENVIRON=$(MULTIARCH_QEMU_ENVIRON) \
		CROSS_BUILD_ENVIRON=$(CROSS_BUILD_ENVIRON) \
		MASTER_KUBERNETES_VERSION=$(MASTER_KUBERNETES_VERSION) \
		MASTER_CRI_DOCKERD=$(MASTER_CRI_DOCKERD) \
		ENABLE_SBOM="$(ENABLE_SBOM)" \
		SECURE_BOOT_DB_CERT='$(subst ','"'"',$(SECURE_BOOT_DB_CERT))' \
			$(if $(vs_host_base_cache),python3 -B tools/bazel/ci/vs_host_base.py,./build_debian.sh) $(LOG)

		$(call vs_rfs_cache_marker,start)
		$(if $(vs_host_base_cache),,$(call SAVE_CACHE,$*,$@))
		$(call vs_rfs_cache_marker,end)

		if [[ -n "$${SONIC_VS_RFS_HANDOFF_SESSION:-}" && "$*" == sonic-vs.bin__vs__rfs.squashfs &&
		      "$(CONFIGURED_ARCH)" == amd64 && "$(CROSS_BUILD_ENVIRON)" != y &&
		      "$(MULTIARCH_QEMU_ENVIRON)" != y ]]; then
			(
				TARGET_MACHINE=vs
				. ./onie-image.conf
				sudo python3 scripts/installer_rootfs_handoff.py store \
					--session "$$SONIC_VS_RFS_HANDOFF_SESSION" --root "$$FILESYSTEM_ROOT" \
					--archive "$@" $(if $(vs_host_base_cache),--host-base-receipt artifacts/vs/host-base-cache.json)
			)
		fi

	fi

	$(FOOTER)

# Rebuild when the VS image store, compression, package batching, or device-data input changes.
ifeq ($(CONFIGURED_PLATFORM),vs)
vs_boot_mode_stamp := $(TARGET_PATH)/.installer-docker-load-on-boot
.PHONY: check-vs-boot-mode
$(vs_boot_mode_stamp): check-vs-boot-mode
	@mkdir -p "$(@D)"
	@printf '%s\n' '$(DOCKER_LOAD_ON_BOOT)' '$(SONIC_BOOT_LAYER_GZIP_LEVEL)' '$(SONIC_SQUASHFS_ZSTD_LEVEL)' '$(SONIC_VS_BATCH_PACKAGES)' '$(vs_device_data_tar)' '$(SONIC_VS_STREAM_ONIE)' | cmp -s - "$@" || \
	    printf '%s\n' '$(DOCKER_LOAD_ON_BOOT)' '$(SONIC_BOOT_LAYER_GZIP_LEVEL)' '$(SONIC_SQUASHFS_ZSTD_LEVEL)' '$(SONIC_VS_BATCH_PACKAGES)' '$(vs_device_data_tar)' '$(SONIC_VS_STREAM_ONIE)' > "$@"
endif

ifeq ($(CONFIGURED_PLATFORM):$(SONIC_VS_CONFIGURED_HOST_CACHE),vs:y)
vs_configured_release := $(TARGET_PATH)/.vs-configured-host-release
$(vs_configured_release): check-vs-boot-mode
	@mkdir -p "$(@D)"
	@printf '%s\n' "$$SONIC_IMAGE_VERSION" | cmp -s - "$@" || printf '%s\n' "$$SONIC_IMAGE_VERSION" > "$@"

$(TARGET_PATH)/sonic-vs.bin: $(vs_configured_release) scripts/build_vs_configured_host.sh \
        tools/bazel/ci/vs_configured_host.py tools/bazel/ci/vs_configured_host.bzl \
        tools/bazel/ci/vs_host_pypi.py tools/bazel/ci/vs_host_pypi.lock
endif

# Strict SBOM generation consumes the package fragment from the .deb build.
# Use the same package for the VS install when SBOM generation is requested.
ifeq ($(ENABLE_SBOM),y)
$(TARGET_PATH)/sonic-vs.bin: private installer_device_data_tar :=
endif

# Debs every installer installs or carries, beside its own _INSTALLS and
# lazy lists. build_sbom.py requires a fragment for each.
SONIC_INSTALLER_IMAGE_DEBS = $(INITRAMFS_TOOLS) \
        $(LINUX_KERNEL) \
        $(LINUX_KBUILD) \
        $(SONIC_DEVICE_DATA) \
        $(IFUPDOWN2) \
        $(MAKEDUMPFILE) \
        $(KDUMP_TOOLS) \
        $(LIBPAM_RADIUS) \
        $(LIBNSS_RADIUS) \
        $(LIBPAM_TACPLUS) \
        $(LIBNSS_TACPLUS) \
        $(MONIT) \
        $(OPENSSH_SERVER) \
        $(PYTHON3_SWSSCOMMON) \
        $(SONIC_DB_CLI) \
        $(SONIC_NETTOOLS) \
        $(SONIC_RSYSLOG_PLUGIN) \
        $(SONIC_UTILITIES_DATA) \
        $(SONIC_CTRMGRD_RS) \
        $(SONIC_HOST_SERVICES_RS) \
        $(SONIC_HOST_SERVICES_DATA) \
        $(SOCAT) \
        $(BASH) \
        $(BASH_TACPLUS) \
        $(AUDISP_TACPLUS) \
        $(SYSLOG_COUNTER) \
        $(SEDUTIL) \
        $(if $(findstring y,$(ENABLE_ZTP)),$(SONIC_ZTP)) \
        $(SONIC_INSTALLER_EXTRA_DEBS) \
        $(if $(findstring y,$(INCLUDE_FIPS)),$(SYMCRYPT_OPENSSL)) \
        $(if $(findstring amd64,$(CONFIGURED_ARCH)),$(RASDAEMON)) \
        $(FIPS_BASEIMAGE_INSTALLERS)

# targets for building installers with base image
$(addprefix $(TARGET_PATH)/, $(SONIC_INSTALLERS)) : private export PASSWORD := $(PASSWORD)
$(addprefix $(TARGET_PATH)/, $(SONIC_INSTALLERS)) : private export BMC_ROOT_ACCOUNT_DEFAULT_PASSWORD := $(BMC_ROOT_ACCOUNT_DEFAULT_PASSWORD)
$(addprefix $(TARGET_PATH)/, $(SONIC_INSTALLERS)) : $(TARGET_PATH)/% : \
        .platform \
        onie-image.conf \
        build_debian.sh \
        scripts/validate_sonic_version.py \
        scripts/installer_step_timing.py \
        $(vs_boot_mode_stamp) \
        $(vs_boot_bundle_inputs) \
        files/build_templates/sonic_version.yml.j2 \
        files/build_templates/sonic_debian_extension.j2 \
        files/build_templates/docker_image_ctl.j2 \
        $(SONIC_DEBIAN_EXTENSION_DEPENDS) \
        scripts/dbg_files.sh \
        $(INSTALLER_SBOM_SCRIPTS) \
        build_image.sh \
        scripts/installer_rootfs_handoff.py \
        $$($$*_INSTALLER_SCRIPTS) \
        $$(addsuffix -install,$$(addprefix $(IMAGE_DISTRO_DEBS_PATH)/,$$($$*_DEPENDS))) \
        $$(addprefix $(IMAGE_DISTRO_DEBS_PATH)/,$$($$*_INSTALLS)) \
        $$(addprefix $(IMAGE_DISTRO_DEBS_PATH)/,$$($$*_LAZY_INSTALLS)) \
        $$(addprefix $(IMAGE_DISTRO_DEBS_PATH)/,$$($$*_LAZY_BUILD_INSTALLS)) \
		$$(addprefix $(PYTHON_WHEELS_PATH)/,$$($$*_PYTHON_WHEELS)) \
        $$(installer_device_data_inputs) \
        $(addprefix $(IMAGE_DISTRO_DEBS_PATH)/,$(filter-out $(SONIC_DEVICE_DATA),$(SONIC_INSTALLER_IMAGE_DEBS))) \
        $$(call vs_installer_inputs,$$($$*_DOCKERS) $$(SONIC_PACKAGES_LOCAL)) \
        $$(addprefix $(FILES_PATH)/,$$($$*_FILES)) \
        $(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_UTILITIES_PY3)) \
        $(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_PY_COMMON_PY2)) \
        $(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_PY_COMMON_PY3)) \
        $(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_CONFIG_ENGINE_PY2)) \
        $(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_CONFIG_ENGINE_PY3)) \
        $(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_PLATFORM_COMMON_PY3)) \
        $(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_PLATFORM_API_PY2)) \
        $(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_PLATFORM_API_PY3)) \
        $(if $(findstring y,$(PDDF_SUPPORT)),$(addprefix $(PYTHON_WHEELS_PATH)/,$(PDDF_PLATFORM_API_BASE_PY2))) \
        $(if $(findstring y,$(PDDF_SUPPORT)),$(addprefix $(PYTHON_WHEELS_PATH)/,$(PDDF_PLATFORM_API_BASE_PY3))) \
        $(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_YANG_MODELS_PY3)) \
        $(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_CTRMGRD)) \
        $(addprefix $(FILES_PATH)/,$($(SONIC_CTRMGRD)_FILES)) \
        $(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_YANG_MGMT_PY3)) \
        $(addprefix $(PYTHON_WHEELS_PATH)/,$(SYSTEM_HEALTH)) \
        $(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_HOST_SERVICES_PY3)) \
        $$(addprefix $(TARGET_PATH)/,$$($$*_RFS_DEPENDS)) \
        $(addprefix $(IMAGE_DISTRO_DEBS_PATH)/,$(LINUX_KBUILD)-install)

	$(HEADER)
	case "$(DOCKER_LOAD_ON_BOOT)" in
	    n) ;;
	    y) case "$(CONFIGURED_PLATFORM):$($*_IMAGE_TYPE)" in vs:onie|vs:kvm|vs:raw) ;; *) echo "DOCKER_LOAD_ON_BOOT=y requires a VS ONIE, KVM or raw installer" >&2; exit 1;; esac ;;
	    *) echo "DOCKER_LOAD_ON_BOOT must be y or n" >&2; exit 1 ;;
	esac
	export DOCKER_LOAD_ON_BOOT="$(DOCKER_LOAD_ON_BOOT)"
	export BUILD_WITH_BAZEL_WHEN_AVAILABLE="$(BUILD_WITH_BAZEL_WHEN_AVAILABLE)"
	export SONIC_BOOT_LAYER_GZIP_LEVEL="$(or $(SONIC_BOOT_LAYER_GZIP_LEVEL),6)"
	export SONIC_SQUASHFS_ZSTD_LEVEL="$(SONIC_SQUASHFS_ZSTD_LEVEL)"
	export SONIC_VS_BATCH_PACKAGES="$(or $(SONIC_VS_BATCH_PACKAGES),0)"
	$(if $(filter target/sonic-vs.bin,$@),
		if [[ "$${SONIC_VS_CONFIGURED_HOST_CACHE:-}" == y ]]; then
			export SONIC_CONFIGURED_HOST_PACKAGES="$(filter %.deb %.whl,$^)"
		fi
	)
	# The receipt is private; only the completed summary bypasses the target log.
	unset SONIC_IMAGE_TIMING_FILE SONIC_IMAGE_TIMING_CONTEXT
	if [[ "$@" = "target/sonic-vs.img.gz" || ( "$@" = "target/sonic-vs.bin" && "$${SONIC_VS_IMAGE_TIMINGS:-}" = 1 ) ]]; then
		SONIC_IMAGE_TIMING_FILE=$$(python3 ./scripts/image_timing.py begin 2>/dev/null) || SONIC_IMAGE_TIMING_FILE=
		export SONIC_IMAGE_TIMING_FILE
		trap 'python3 ./scripts/image_timing.py discard 2>/dev/null || true' EXIT
	fi
	# Pass initramfs and linux kernel explicitly. They are used for all platforms
	export debs_path="$(IMAGE_DISTRO_DEBS_PATH)"
	export installer_device_data_tar="$(installer_device_data_tar)"
	export files_path="$(FILES_PATH)"
	export python_debs_path="$(PYTHON_DEBS_PATH)"
	export initramfs_tools="$(IMAGE_DISTRO_DEBS_PATH)/$(INITRAMFS_TOOLS)"
	export linux_kernel="$(IMAGE_DISTRO_DEBS_PATH)/$(LINUX_KERNEL)"
	export onie_recovery_image="$(FILES_PATH)/$(ONIE_RECOVERY_IMAGE)"
	export onie_recovery_kvm_4asic_image="$(FILES_PATH)/$(ONIE_RECOVERY_KVM_4ASIC_IMAGE)"
	export onie_recovery_kvm_6asic_image="$(FILES_PATH)/$(ONIE_RECOVERY_KVM_6ASIC_IMAGE)"
	export kversion="$(KVERSION)"
	export image_type="$($*_IMAGE_TYPE)"
	export sonicadmin_user="$(USERNAME)"
	export sonic_asic_platform="$(patsubst %-$(CONFIGURED_ARCH),%,$(CONFIGURED_PLATFORM))"
	export enable_organization_extensions="$(ENABLE_ORGANIZATION_EXTENSIONS)"
	export enable_ztp="$(ENABLE_ZTP)"
	export enable_bmc_ztp="$(ENABLE_BMC_ZTP)"
	export enable_ram2disk="$(ENABLE_RAM2DISK)"
	export include_teamd="$(INCLUDE_TEAMD)"
	export include_router_advertiser="$(INCLUDE_ROUTER_ADVERTISER)"
	export sonic_su_dev_signing_key="$(SECURE_UPGRADE_DEV_SIGNING_KEY)"
	export sonic_su_signing_cert="$(SECURE_UPGRADE_SIGNING_CERT)"
	export sonic_su_kernel_cafile="$(SECURE_UPGRADE_KERNEL_CAFILE)"
	export sonic_su_mode="$(SECURE_UPGRADE_MODE)"
	export SECURE_UPGRADE_MODE="$${sonic_su_mode}"
	export sonic_su_prod_signing_tool="/sonic/scripts/$(shell basename -- $(SECURE_UPGRADE_PROD_SIGNING_TOOL))"
	export include_system_otel="$(INCLUDE_SYSTEM_OTEL)"
	export include_system_gnmi="$(INCLUDE_SYSTEM_GNMI)"
	export include_system_bmp="$(INCLUDE_SYSTEM_BMP)"
	export include_system_eventd="$(INCLUDE_SYSTEM_EVENTD)"
	export build_reduce_image_size="$(BUILD_REDUCE_IMAGE_SIZE)"
	export include_restapi="$(INCLUDE_RESTAPI)"
	export include_nat="$(INCLUDE_NAT)"
	export include_p4rt="$(INCLUDE_P4RT)"
	export include_snmp="$(INCLUDE_SNMP)"
	export include_lldp="$(INCLUDE_LLDP)"
	export include_redfish="$(INCLUDE_REDFISH)"
	export include_sflow="$(INCLUDE_SFLOW)"
	export enable_auto_tech_support="$(ENABLE_AUTO_TECH_SUPPORT)"
	export enable_asan="$(ENABLE_ASAN)"
	export include_macsec="$(INCLUDE_MACSEC)"
	export include_dhcp_server="$(INCLUDE_DHCP_SERVER)"
	export include_mgmt_framework="$(INCLUDE_MGMT_FRAMEWORK)"
	export include_iccpd="$(INCLUDE_ICCPD)"
	export include_dash_ha="$(INCLUDE_DASH_HA)"
	export include_stp="$(INCLUDE_STP)"
	export pddf_support="$(PDDF_SUPPORT)"
	export include_pde="$(INCLUDE_PDE)"
	export shutdown_bgp_on_start="$(SHUTDOWN_BGP_ON_START)"
	export default_buffer_model="$(SONIC_BUFFER_MODEL)"
	export include_kubernetes="$(INCLUDE_KUBERNETES)"
	export include_kubernetes_master="$(INCLUDE_KUBERNETES_MASTER)"
	$(foreach kv,$(SONIC_INSTALLER_EXTRA_EXPORTS),export $(kv);)
	export kube_docker_proxy="$(KUBE_DOCKER_PROXY)"
	export enable_pfcwd_on_start="$(ENABLE_PFCWD_ON_START)"
	export installer_debs="$(addprefix $(IMAGE_DISTRO_DEBS_PATH)/,$($*_INSTALLS) $(FIPS_BASEIMAGE_INSTALLERS) $(SOCAT))"
	export installer_python_debs="$(addprefix $(IMAGE_DISTRO_DEBS_PATH)/,$(FIPS_BASEIMAGE_PYTHON_INSTALLERS))"
	# Build the per-platform mapping in Bash, not in the bash -c argument.
	# Keep it in memory: never save the expanded installer recipe or environment.
	_lazy_installer_debs=()
	$(foreach deb,$($*_LAZY_INSTALLS),\
		for _lazy_device in $(foreach device,$($(deb)_PLATFORM),"$(device)"); do \
			_lazy_installer_debs+=("$${_lazy_device}@$(IMAGE_DISTRO_DEBS_PATH)/$(deb)"); \
		done;)
	export lazy_installer_debs="$${_lazy_installer_debs[*]}"
	unset _lazy_installer_debs _lazy_device
	export lazy_build_installer_debs="$(foreach deb, $($*_LAZY_BUILD_INSTALLS), $(addprefix $($(deb)_MACHINE)|,$(deb)))"
	export scapy_wheel="$(PYTHON_WHEELS_PATH)/$(SCAPY)"
	export installer_python_wheels="$(addprefix $(PYTHON_WHEELS_PATH)/,$(filter-out $(SCAPY),$($*_PYTHON_WHEELS)))"
	export installer_images="$(foreach docker, $($*_DOCKERS),\
				$(addprefix $($(docker:-dbg.gz=.gz)_PACKAGE_NAME)|,\
				$(addprefix $($(docker:-dbg.gz=.gz)_PATH)|,\
				$(addprefix $($(docker:-dbg.gz=.gz)_MACHINE)|,\
				$(addprefix $(TARGET_PATH)/,$(addsuffix :$($(docker:-dbg.gz=.gz)_VERSION),$(docker)))))))"
	export sonic_packages="$(foreach package, $(SONIC_PACKAGES),\
				$(addsuffix |$($(package)_DEFAULT_FEATURE_STATE_ENABLED),\
				$(addsuffix |$($(package)_DEFAULT_FEATURE_OWNER),\
				$(addsuffix |$($(package)_VERSION),\
				$(addsuffix |$($(package)_REPOSITORY), $(package))))))"
	export sonic_local_packages="$(foreach package, $(SONIC_PACKAGES_LOCAL),\
				$(addsuffix |$($(package)_DEFAULT_FEATURE_STATE_ENABLED),\
				$(addsuffix |$($(package)_DEFAULT_FEATURE_OWNER),\
				$(addsuffix |$(addprefix $(TARGET_PATH)/, $(package)), $(package)))))"
	export sonic_py_common_py2_wheel_path="$(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_PY_COMMON_PY2))"
	export sonic_py_common_py3_wheel_path="$(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_PY_COMMON_PY3))"
	export config_engine_py2_wheel_path="$(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_CONFIG_ENGINE_PY2))"
	export config_engine_py3_wheel_path="$(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_CONFIG_ENGINE_PY3))"
	export platform_common_py3_wheel_path="$(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_PLATFORM_COMMON_PY3))"
	export redis_dump_load_py3_wheel_path="$(addprefix $(PYTHON_WHEELS_PATH)/,$(REDIS_DUMP_LOAD_PY3))"
	export install_debug_image="$(INSTALL_DEBUG_TOOLS)"
	export sonic_yang_models_py3_wheel_path="$(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_YANG_MODELS_PY3))"
	export sonic_ctrmgmt_py3_wheel_path="$(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_CTRMGRD))"
	export sonic_yang_mgmt_py3_wheel_path="$(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_YANG_MGMT_PY3))"
	export multi_instance="false"
	export python_swss_debs="$(addprefix $(IMAGE_DISTRO_DEBS_PATH)/,$($(LIBSWSSCOMMON)_RDEPENDS))"
	export python_swss_debs+=" $(addprefix $(IMAGE_DISTRO_DEBS_PATH)/,$(LIBSWSSCOMMON)) $(addprefix $(IMAGE_DISTRO_DEBS_PATH)/,$(PYTHON_SWSSCOMMON)) $(addprefix $(IMAGE_DISTRO_DEBS_PATH)/,$(PYTHON3_SWSSCOMMON))"
	export sonic_utilities_py3_wheel_path="$(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_UTILITIES_PY3))"
	export sonic_host_services_py3_wheel_path="$(addprefix $(PYTHON_WHEELS_PATH)/,$(SONIC_HOST_SERVICES_PY3))"
	export components="$(foreach component,$(notdir $^),\
		$(shell [[ ! -z '$($(component)_VERSION)' && ! -z '$($(component)_NAME)' ]] && \
			echo $($(component)_NAME)==$($(component)_VERSION)))"
	export include_mux="$(INCLUDE_MUX)"
	export include_bootchart="$(INCLUDE_BOOTCHART)"
	export enable_bootchart="$(ENABLE_BOOTCHART)"
	export enable_multidb="$(ENABLE_MULTIDB)"
	export ENABLE_MULTIDB="$(ENABLE_MULTIDB)"
	export ENABLE_VRF_STRICT="$(ENABLE_VRF_STRICT)"
	export ENABLE_FRR_SNMP_AGENT="$(ENABLE_FRR_SNMP_AGENT)"
	$(foreach docker, $($*_DOCKERS),\
		export docker_image="$(docker)"
		export docker_image_name="$(basename $(docker))"
		export docker_container_name="$($(docker:-dbg.gz=.gz)_CONTAINER_NAME)"
		export mount_default_tmpfs="y"
		$(eval $(docker:-dbg.gz=.gz)_RUN_OPT += $($(docker:-dbg.gz=.gz)_$($*_IMAGE_TYPE)_RUN_OPT))
		export docker_image_run_opt="$($(docker:-dbg.gz=.gz)_RUN_OPT)"

		if [ -f files/build_templates/$($(docker:-dbg.gz=.gz)_CONTAINER_NAME).service.j2 ]; then
			j2 files/build_templates/$($(docker:-dbg.gz=.gz)_CONTAINER_NAME).service.j2 > $($(docker:-dbg.gz=.gz)_CONTAINER_NAME).service

			# Set the flag GLOBAL for all the global system-wide dockers.
			$(if $(shell ls files/build_templates/$($(docker:-dbg.gz=.gz)_CONTAINER_NAME).service.j2 2>/dev/null),\
				$(eval $(docker:-dbg.gz=.gz)_GLOBAL = yes)
			)
		fi
		# Any service template, inside instance directory, will be used to generate .service and @.service file.
		if [ -f files/build_templates/per_namespace/$($(docker:-dbg.gz=.gz)_CONTAINER_NAME).service.j2 ]; then
			export multi_instance="true"
			j2 files/build_templates/per_namespace/$($(docker:-dbg.gz=.gz)_CONTAINER_NAME).service.j2 > $($(docker:-dbg.gz=.gz)_CONTAINER_NAME)@.service
			$(if $(shell ls files/build_templates/per_namespace/$($(docker:-dbg.gz=.gz)_CONTAINER_NAME).service.j2 2>/dev/null),\
				$(eval $(docker:-dbg.gz=.gz)_TEMPLATE = yes)
			)
			export multi_instance="false"
			j2 files/build_templates/per_namespace/$($(docker:-dbg.gz=.gz)_CONTAINER_NAME).service.j2 > $($(docker:-dbg.gz=.gz)_CONTAINER_NAME).service
		fi
		# Any service template, inside share_image directory, will be used to generate -chassis.service file.
		# TODO: need better way to name the image-shared service
		if [ -f files/build_templates/share_image/$($(docker:-dbg.gz=.gz)_CONTAINER_NAME).service.j2 ]; then
			j2 files/build_templates/share_image/$($(docker:-dbg.gz=.gz)_CONTAINER_NAME).service.j2 > $($(docker:-dbg.gz=.gz)_CONTAINER_NAME)-chassis.service
			$(if $(shell ls files/build_templates/share_image/$($(docker:-dbg.gz=.gz)_CONTAINER_NAME).service.j2 2>/dev/null),\
				$(eval $(docker:-dbg.gz=.gz)_SHARE = yes)
			)
		fi

		j2 files/build_templates/docker_image_ctl.j2 > $($(docker:-dbg.gz=.gz)_CONTAINER_NAME).sh
		chmod +x $($(docker:-dbg.gz=.gz)_CONTAINER_NAME).sh

		$(if $($(docker:-dbg.gz=.gz)_MACHINE),\
			mv $($(docker:-dbg.gz=.gz)_CONTAINER_NAME).sh $($(docker:-dbg.gz=.gz)_MACHINE)_$($(docker:-dbg.gz=.gz)_CONTAINER_NAME).sh
		)
	)

	# Exported variables are used by sonic_debian_extension.sh
	export installer_start_scripts="$(foreach docker, $($*_DOCKERS),$(addsuffix .sh, $($(docker:-dbg.gz=.gz)_CONTAINER_NAME)))"
	export feature_vs_image_names="$(foreach docker, $($*_DOCKERS), $(addsuffix :, $($(docker:-dbg.gz=.gz)_CONTAINER_NAME):$(docker:-dbg.gz=.gz)))"

	# Marks template services with an "@" according to systemd convention
	# If the $($docker)_TEMPLATE) variable is set, the service will be treated as a template
	# If the $($docker)_GLOBAL) and $($docker)_TEMPLATE) variables are set the service will be added both as a global and template service.
	$(foreach docker, $($*_DOCKERS),\
		$(if $($(docker:-dbg.gz=.gz)_TEMPLATE),\
			$(if $($(docker:-dbg.gz=.gz)_GLOBAL),\
				$(eval SERVICES += "$(addsuffix .service, $($(docker:-dbg.gz=.gz)_CONTAINER_NAME))")\
			)\
			$(eval SERVICES += "$(addsuffix @.service, $($(docker:-dbg.gz=.gz)_CONTAINER_NAME))"),\
			$(eval SERVICES += "$(addsuffix .service, $($(docker:-dbg.gz=.gz)_CONTAINER_NAME))")
		)
		$(if $($(docker:-dbg.gz=.gz)_SHARE),\
			$(eval SERVICES += "$(addsuffix -chassis.service, $($(docker:-dbg.gz=.gz)_CONTAINER_NAME))")
		)
	)
	export installer_services="$(SERVICES)"

	export installer_extra_files="$(foreach docker, $($*_DOCKERS), $(foreach file, $($(docker:-dbg.gz=.gz)_BASE_IMAGE_FILES), $($(docker:-dbg.gz=.gz)_PATH)/base_image_files/$(file)))"

	j2 -f env files/initramfs-tools/union-mount.j2 onie-image.conf > files/initramfs-tools/union-mount
	j2 -f env files/initramfs-tools/arista-convertfs.j2 onie-image.conf > files/initramfs-tools/arista-convertfs

	$(if $($*_DOCKERS),
		j2 files/build_templates/sonic_debian_extension.j2 > sonic_debian_extension.sh
		chmod +x sonic_debian_extension.sh,
	)

	export RFS_SPLIT_FIRST_STAGE=n
	export RFS_SPLIT_LAST_STAGE=y

	# Build images for the MACHINE, DEPENDENT_MACHINE defined.
	$(foreach dep_machine, $($*_MACHINE) $($*_DEPENDENT_MACHINE), \
		DEBUG_IMG="$(INSTALL_DEBUG_TOOLS)" \
		DEBUG_SRC_ARCHIVE_DIRS="$(DBG_SRC_ARCHIVE)" \
		DEBUG_SRC_ARCHIVE_FILE="$(DBG_SRC_ARCHIVE_FILE)" \
			scripts/dbg_files.sh

		RFS_SQUASHFS_NAME=$*__$(dep_machine)__rfs.squashfs \
		DEBUG_IMG="$(INSTALL_DEBUG_TOOLS)" \
		DEBUG_SRC_ARCHIVE_FILE="$(DBG_SRC_ARCHIVE_FILE)" \
		USERNAME="$(USERNAME)" \
		PASSWORD="$${PASSWORD}" \
		CHANGE_DEFAULT_PASSWORD="$(CHANGE_DEFAULT_PASSWORD)" \
		BMC_NOS_ACCOUNT_USERNAME="$(BMC_NOS_ACCOUNT_USERNAME)" \
		BMC_ROOT_ACCOUNT_DEFAULT_PASSWORD="$${BMC_ROOT_ACCOUNT_DEFAULT_PASSWORD}" \
		TARGET_MACHINE=$(dep_machine) \
		IMAGE_TYPE=$($*_IMAGE_TYPE) \
		TARGET_PATH=$(TARGET_PATH) \
		ONIE_IMAGE_PART_SIZE=$(ONIE_IMAGE_PART_SIZE) \
		SONIC_ENFORCE_VERSIONS=$(SONIC_ENFORCE_VERSIONS) \
		TRUSTED_GPG_URLS=$(TRUSTED_GPG_URLS) \
		BUILD_PACKAGES_URL=$(BUILD_PACKAGES_URL) \
		DBGOPT='$(DBGOPT)' \
		SONIC_VERSION_CACHE=$(SONIC_VERSION_CACHE) \
		$(SONIC_DEBIAN_EXTRA_ENV) \
		MULTIARCH_QEMU_ENVIRON=$(MULTIARCH_QEMU_ENVIRON) \
		CROSS_BUILD_ENVIRON=$(CROSS_BUILD_ENVIRON) \
		BUILD_REDUCE_IMAGE_SIZE=$(BUILD_REDUCE_IMAGE_SIZE) \
		MASTER_KUBERNETES_VERSION=$(MASTER_KUBERNETES_VERSION) \
		MASTER_KUBERNETES_CONTAINER_IMAGE_VERSION=$(MASTER_KUBERNETES_CONTAINER_IMAGE_VERSION) \
		MASTER_PAUSE_VERSION=$(MASTER_PAUSE_VERSION) \
		MASTER_COREDNS_VERSION=$(MASTER_COREDNS_VERSION) \
		MASTER_ETCD_VERSION=$(MASTER_ETCD_VERSION) \
		MASTER_CRI_DOCKERD=$(MASTER_CRI_DOCKERD) \
		MASTER_UI_METRIC_VERSION=$(MASTER_UI_METRIC_VERSION) \
		MASTER_UI_DASH_VERSION=$(MASTER_UI_DASH_VERSION) \
		ENABLE_SBOM="$(ENABLE_SBOM)" \
		TARGET_PATH="$(TARGET_PATH)" \
		SECURE_BOOT_DB_CERT='$(subst ','"'"',$(SECURE_BOOT_DB_CERT))' \
			./build_debian.sh $(LOG)

		USERNAME="$(USERNAME)" \
		PASSWORD="$${PASSWORD}" \
		BMC_NOS_ACCOUNT_USERNAME="$(BMC_NOS_ACCOUNT_USERNAME)" \
		BMC_ROOT_ACCOUNT_DEFAULT_PASSWORD="$${BMC_ROOT_ACCOUNT_DEFAULT_PASSWORD}" \
		TARGET_MACHINE=$(dep_machine) \
		IMAGE_TYPE=$($*_IMAGE_TYPE) \
		ONIE_IMAGE_PART_SIZE=$(ONIE_IMAGE_PART_SIZE) \
		SONIC_ENABLE_IMAGE_SIGNATURE="$(SONIC_ENABLE_IMAGE_SIGNATURE)" \
		SECURE_UPGRADE_MODE="$(SECURE_UPGRADE_MODE)" \
		SECURE_UPGRADE_DEV_SIGNING_KEY="$(SECURE_UPGRADE_DEV_SIGNING_KEY)" \
		SECURE_UPGRADE_SIGNING_CERT="$(SECURE_UPGRADE_SIGNING_CERT)" \
		SECURE_UPGRADE_KERNEL_CAFILE="$(SECURE_UPGRADE_KERNEL_CAFILE)" \
		SECURE_UPGRADE_PROD_SIGNING_TOOL="$(SECURE_UPGRADE_PROD_SIGNING_TOOL)" \
		SECURE_UPGRADE_PROD_TOOL_ARGS="$(SECURE_UPGRADE_PROD_TOOL_ARGS)" \
		SECURE_UPGRADE_VERIFY_MODULE_SIGNATURES="$(SECURE_UPGRADE_VERIFY_MODULE_SIGNATURES)" \
		SIGNING_KEY="$(SIGNING_KEY)" \
		SIGNING_CERT="$(SIGNING_CERT)" \
		CA_CERT="$(CA_CERT)" \
		TARGET_PATH="$(TARGET_PATH)" \
			./build_image.sh $(LOG)

		printf '%s\n' $${installer_images} | \
			awk -F'|' -v machine="$(dep_machine)" \
				'$$3 == "" || $$3 == machine { image = $$4; sub(/:[^:]*$$/, "", image); print image }' \
				> "$(TARGET_PATH)/$(subst $($*_MACHINE),$(dep_machine),$*).dockers"

		# SBOM emit runs AFTER build_image.sh so the artifact (.bin /
		# .swi / .img.gz) already exists on disk: sbom_emit_provenance.py
		# needs it to compute the subject SHA-256 for the in-toto
		# attestation. SBOM_TARGET_ARTIFACT is the actual basename
		# of what was just built. The outer foreach iterates over
		# $*_MACHINE + $*_DEPENDENT_MACHINE, and each iteration's
		# build_image.sh writes to sonic-$(dep_machine)<suffix> (per
		# onie-image.conf: OUTPUT_ONIE_IMAGE=target/sonic-$TARGET_MACHINE.bin,
		# OUTPUT_ABOOT_IMAGE=target/sonic-aboot-$TARGET_MACHINE.swi, etc.).
		# We derive the per-variant artifact name by substituting the
		# primary machine for the current dep_machine in $* so each
		# variant gets its own .cdx.json / .spdx.json / .intoto.json:
		#   sonic-broadcom.bin       -> sonic-broadcom{,-dnx,-legacy-th}.bin
		#   sonic-aboot-broadcom.swi -> sonic-aboot-broadcom{,-dnx}.swi
		#   sonic-vs.img.gz          -> sonic-vs.img.gz (single machine)
		ENABLE_SBOM="$(ENABLE_SBOM)" \
		SBOM_FORMAT="$(SBOM_FORMAT)" \
		SBOM_SCAN_TOOL="$(SBOM_SCAN_TOOL)" \
		SBOM_INCLUDE_LICENSES="$(SBOM_INCLUDE_LICENSES)" \
		SBOM_STRICT="$(SBOM_STRICT)" \
		SBOM_TARGET_ARTIFACT="$(subst $($*_MACHINE),$(dep_machine),$*)" \
		TARGET_PATH="$(TARGET_PATH)" \
		TARGET_MACHINE="$(dep_machine)" \
		CONFIGURED_ARCH="$(CONFIGURED_ARCH)" \
		CONFIGURED_PLATFORM="$(CONFIGURED_PLATFORM)" \
		SONIC_VERSION_CONTROL_COMPONENTS="$(SONIC_VERSION_CONTROL_COMPONENTS)" \
		SBOM_INSTALLER_DOCKERS="$($*_DOCKERS)" \
		SBOM_INSTALLER_DEBS="$($*_INSTALLS) $($*_LAZY_INSTALLS) $($*_LAZY_BUILD_INSTALLS) $(SONIC_INSTALLER_IMAGE_DEBS)" \
		SBOM_INSTALLER_DEBS_PATH="$(IMAGE_DISTRO_DEBS_PATH)" \
		SBOM_INSTALLER_WHEELS="$($*_PYTHON_WHEELS)" \
		BUILD_WITH_BAZEL_WHEN_AVAILABLE="$(BUILD_WITH_BAZEL_WHEN_AVAILABLE)" \
			./scripts/build_sbom.sh $(LOG)
	)

	$(foreach docker, $($*_DOCKERS), \
		rm -f *$($(docker:-dbg.gz=.gz)_CONTAINER_NAME).sh
		rm -f $($(docker:-dbg.gz=.gz)_CONTAINER_NAME).service
		rm -f $($(docker:-dbg.gz=.gz)_CONTAINER_NAME)@.service
	)

	$(if $($*_DOCKERS),
		rm sonic_debian_extension.sh,
	)

	# Provide a hook that modules may use for post-build activities
	$(if $($*_POST_BUILD_HOOK), \
		$($*_POST_BUILD_HOOK) $(LOG) || echo WARNING: Hook for module $* failed - continuing ... \
	)

	chmod a+x $@
	# Reached only on success, after cleanup; relay outside the target log.
	if [ -n "$${SONIC_IMAGE_TIMING_FILE:-}" ]; then
		python3 ./scripts/image_timing.py end "$@" 2>/dev/null || true
	fi
	$(FOOTER)

SONIC_TARGET_LIST += $(addprefix $(TARGET_PATH)/, $(SONIC_INSTALLERS))

###############################################################################
## Clean targets
###############################################################################

SONIC_CLEAN_DEBS = $(addsuffix -clean,$(addprefix $(DEBS_PATH)/, \
		   $(SONIC_ONLINE_DEBS) \
		   $(SONIC_COPY_DEBS) \
		   $(SONIC_MAKE_DEBS) \
		   $(SONIC_DPKG_DEBS) \
		   $(SONIC_DERIVED_DEBS) \
		   $(SONIC_EXTRA_DEBS) $(SONIC_BAZEL_KERNEL_DEBS)))

SONIC_CLEAN_FILES = $(addsuffix -clean,$(addprefix $(FILES_PATH)/, \
		   $(SONIC_ONLINE_FILES) \
		   $(SONIC_COPY_FILES) \
		   $(SONIC_MAKE_FILES)))

SONIC_CLEAN_PHONIES = $(addsuffix -clean,$(addprefix $(PHONY_PATH)/, \
		   $(SONIC_PHONIES)))

$(SONIC_CLEAN_DEBS) :: $(DEBS_PATH)/%-clean : .platform $$(addsuffix -clean,$$(addprefix $(DEBS_PATH)/,$$($$*_MAIN_DEB)))
	$(Q)# remove derived or extra targets if main one is removed, because we treat them
	$(Q)# as part of one package
	$(Q)rm -f $(addprefix $(DEBS_PATH)/, $* $($*_DERIVED_DEBS) $($*_EXTRA_DEBS))

$(SONIC_CLEAN_FILES) :: $(FILES_PATH)/%-clean : .platform
	$(Q)rm -f $(FILES_PATH)/$*

$(SONIC_CLEAN_PHONIES) :: $(PHONY_PATH)/%-clean : .platform
	$(Q)rm -f $(PHONY_PATH)/$*

SONIC_CLEAN_TARGETS += $(addsuffix -clean,$(addprefix $(TARGET_PATH)/, \
		       $(SONIC_DOCKER_IMAGES) \
		       $(SONIC_DOCKER_DBG_IMAGES) \
		       $(SONIC_SIMPLE_DOCKER_IMAGES) \
		       $(SONIC_INSTALLERS) \
		       $(SONIC_RFS_TARGETS)))

$(SONIC_CLEAN_TARGETS) :: $(TARGET_PATH)/%-clean : .platform
	$(Q)rm -rf $(TARGET_PATH)/$* target/versions/dockers/$(subst .gz,,$*)

SONIC_CLEAN_STDEB_DEBS = $(addsuffix -clean,$(addprefix $(PYTHON_DEBS_PATH)/, \
		     $(SONIC_PYTHON_STDEB_DEBS)))
$(SONIC_CLEAN_STDEB_DEBS) :: $(PYTHON_DEBS_PATH)/%-clean : .platform
	$(Q)rm -f $(PYTHON_DEBS_PATH)/$*

SONIC_CLEAN_WHEELS = $(addsuffix -clean,$(addprefix $(PYTHON_WHEELS_PATH)/, \
		     $(SONIC_PYTHON_WHEELS)))
$(SONIC_CLEAN_WHEELS) :: $(PYTHON_WHEELS_PATH)/%-clean : .platform
	$(Q)rm -f $(PYTHON_WHEELS_PATH)/$*

clean-logs :: .platform
	$(Q)rm -f $(TARGET_PATH)/*.log $(DEBS_PATH)/*.log $(FILES_PATH)/*.log $(PYTHON_DEBS_PATH)/*.log $(PYTHON_WHEELS_PATH)/*.log
clean-versions :: .platform
	@rm -rf target/versions/*

vclean:: .platform
	@sudo rm -rf target/vcache/* target/baseimage*

clean-docker :: .platform
	@echo "=== Cleaning stale Docker build artifacts ==="
	@# Remove old sonic-slave images (keep only the current tag)
	@for img in sonic-slave-bookworm sonic-slave-trixie \
	            sonic-slave-bookworm-$(USERNAME) sonic-slave-trixie-$(USERNAME) \
	            tmp-sonic-slave-bookworm tmp-sonic-slave-trixie; do \
		current_id=$$(docker images --format '{{.ID}}' $$img:$(SLAVE_TAG) 2>/dev/null); \
		for old_id in $$(docker images --format '{{.ID}} {{.Repository}}:{{.Tag}}' $$img 2>/dev/null | \
			grep -v "$$current_id" | awk '{print $$2}'); do \
			echo "Removing old image: $$old_id"; \
			docker rmi -f $$old_id 2>/dev/null || true; \
		done; \
	done
	@# Remove dangling images
	@dangling=$$(docker images -q --filter 'dangling=true' 2>/dev/null); \
	if [ -n "$$dangling" ]; then \
		echo "Removing $$(echo $$dangling | wc -w) dangling images..."; \
		docker rmi -f $$dangling 2>/dev/null || true; \
	fi
	@# Remove stopped build containers
	@stopped=$$(docker ps -aq --filter 'status=exited' --filter 'name=sonic' 2>/dev/null); \
	if [ -n "$$stopped" ]; then \
		echo "Removing $$(echo $$stopped | wc -w) stopped containers..."; \
		docker rm $$stopped 2>/dev/null || true; \
	fi
	@# Prune build cache
	@echo "Pruning Docker build cache..."
	@docker builder prune -f 2>/dev/null || true
	@echo "=== Docker cleanup complete ==="
	@docker system df 2>/dev/null || true

clean :: .platform clean-logs clean-versions $$(SONIC_CLEAN_DEBS) $$(SONIC_CLEAN_FILES) $$(SONIC_CLEAN_PHONIES) $$(SONIC_CLEAN_TARGETS) $$(SONIC_CLEAN_STDEB_DEBS) $$(SONIC_CLEAN_WHEELS)

###############################################################################
## all
###############################################################################

all : .platform $$(addprefix $(TARGET_PATH)/,$$(SONIC_ALL))

bookworm : $$(addprefix $(TARGET_PATH)/,$$(BOOKWORM_DOCKER_IMAGES)) \
          $$(addprefix $(TARGET_PATH)/,$$(BOOKWORM_DBG_DOCKER_IMAGES))

bullseye : $$(addprefix $(TARGET_PATH)/,$$(BULLSEYE_DOCKER_IMAGES)) \
          $$(addprefix $(TARGET_PATH)/,$$(BULLSEYE_DBG_DOCKER_IMAGES))

###############################################################################
## Standard targets
###############################################################################

###############################################################################
## ccache targets
###############################################################################
ccache-stats :
ifeq ($(SONIC_CONFIG_USE_CCACHE),y)
	CCACHE_DIR=$(CCACHE_DIR) ccache -s
else
	@echo "ccache is not enabled. Set SONIC_CONFIG_USE_CCACHE=y in rules/config.user"
endif

ccache-clear :
	rm -rf $(TARGET_PATH)/ccache
	@echo "ccache cleared"

.PHONY : ccache-stats ccache-clear

.PHONY : $(SONIC_CLEAN_DEBS) $(SONIC_CLEAN_FILES) $(SONIC_CLEAN_PHONIES) $(SONIC_CLEAN_TARGETS) $(SONIC_CLEAN_STDEB_DEBS) $(SONIC_CLEAN_WHEELS) $(SONIC_PHONY_TARGETS) clean distclean configure build-report

.INTERMEDIATE : $(SONIC_INSTALL_DEBS) $(SONIC_INSTALL_WHEELS) $(DOCKER_LOAD_TARGETS) docker-start .platform

## To build some commonly used libs. Some submodules depend on these libs.
## It is used in component pipelines. For example: swss needs libnl, libyang

lib-packages: $(addprefix $(DEBS_PATH)/,$(LIBNL3) $(LIBYANG3) $(LIBYANG3_PY3) $(PROTOBUF) $(LIB_SONIC_DASH_API) $(LIBFIB))
