# ONIE installer for Aspeed BMC platform with U-Boot

SONIC_ONE_IMAGE = sonic-aspeed-arm64.bin
$(SONIC_ONE_IMAGE)_ARCH = arm64
$(SONIC_ONE_IMAGE)_MACHINE = aspeed
$(SONIC_ONE_IMAGE)_PLATFORM = aspeed
$(SONIC_ONE_IMAGE)_IMAGE_TYPE = onie

# Aspeed BMC is a minimal embedded platform - only include essential components
DISABLED_PACKAGES_LOCAL = $(DOCKER_DHCP_RELAY) $(DOCKER_SFLOW) $(DOCKER_MGMT_FRAMEWORK) \
                          $(DOCKER_NAT) $(DOCKER_TEAMD) $(DOCKER_ROUTER_ADVERTISER) \
                          $(DOCKER_MUX) $(DOCKER_MACSEC) \
                          $(DOCKER_EVENTD) $(DOCKER_DASH_HA) $(DOCKER_STP) \
                          $(DOCKER_RESTAPI)

# Aspeed BMC does not ship eventd / snmp / radv / restapi / teamd as features.
# Disable their INCLUDE_* flags so the rendered init_cfg.json FEATURE table does
# not advertise them as enabled, which would otherwise cause "show feature status"
# and tools/tests that trust it to try to operate on systemd units that do not
# exist on BMC.
DISABLED_FEATURE_FLAGS = INCLUDE_SYSTEM_EVENTD \
                         INCLUDE_SNMP \
                         INCLUDE_ROUTER_ADVERTISER \
                         INCLUDE_RESTAPI \
                         INCLUDE_TEAMD

$(info [aspeed] Filtering out packages: $(DISABLED_PACKAGES_LOCAL))
$(info [aspeed] Disabling feature flags: $(DISABLED_FEATURE_FLAGS))

SONIC_PACKAGES_LOCAL := $(filter-out $(DISABLED_PACKAGES_LOCAL), $(SONIC_PACKAGES_LOCAL))
$(foreach feature, $(DISABLED_FEATURE_FLAGS), $(eval override $(feature)=n))

$(SONIC_ONE_IMAGE)_INSTALLS += $(SYSTEMD_SONIC_GENERATOR)
$(SONIC_ONE_IMAGE)_INSTALLS += $(ASPEED_PLATFORM_SERVICES)
$(SONIC_ONE_IMAGE)_LAZY_INSTALLS += $(ASPEED_EVB_AST2700_PLATFORM_MODULE)
$(SONIC_ONE_IMAGE)_LAZY_INSTALLS += $(NEXTHOP_COMMON_PLATFORM_MODULE)
$(SONIC_ONE_IMAGE)_LAZY_INSTALLS += $(ASPEED_NEXTHOP_B27_PLATFORM_MODULE)
$(SONIC_ONE_IMAGE)_LAZY_INSTALLS += $(ASPEED_NVIDIA_AST2700_BMC_PLATFORM_MODULE)
$(SONIC_ONE_IMAGE)_LAZY_INSTALLS += $(ARISTA_PLATFORM_MODULE_ALL)
$(SONIC_ONE_IMAGE)_LAZY_INSTALLS += $(NOKIA_BMC_H6_128_PLATFORM_MODULE)
# MCTP / PLDM-FW utilities are lazy-installed only on the NVIDIA AST2700 BMC.
$(MCTP)_PLATFORM = arm64-aspeed_nvidia_ast2700_bmc-r0
$(PLDM_FW)_PLATFORM = arm64-aspeed_nvidia_ast2700_bmc-r0
$(SONIC_ONE_IMAGE)_LAZY_INSTALLS += $(MCTP)
$(SONIC_ONE_IMAGE)_LAZY_INSTALLS += $(PLDM_FW)
$(SONIC_ONE_IMAGE)_INSTALLS += $(ASPEED_APP)
# ispvme (Lattice CPLD JTAG update) is lazy-installed only on the NVIDIA AST2700 BMC.
$(ISPVME)_PLATFORM = arm64-aspeed_nvidia_ast2700_bmc-r0
$(SONIC_ONE_IMAGE)_LAZY_INSTALLS += $(ISPVME)

# NVIDIA hw-management-bmc
$(SONIC_ONE_IMAGE)_LAZY_INSTALLS += $(MLNX_HW_MANAGEMENT_BMC)

# BMC allowlist: only these may appear in the installer; actual set is intersected with
# SONIC_INSTALL_DOCKER_IMAGES, so each entry's own INCLUDE_* flag (e.g.
# INCLUDE_REDFISH + INCLUDE_SONIC_REDFISH for DOCKER_SONIC_REDFISH, see
# rules/docker-sonic-redfish.mk) is respected without duplicating that logic here.
ASPEED_BMC_EMBEDDED_DOCKERS = $(DOCKER_DATABASE) $(DOCKER_GNMI) $(DOCKER_PLATFORM_MONITOR) \
                              $(DOCKER_LLDP) $(DOCKER_SYSMGR) $(DOCKER_SONIC_REDFISH)
$(SONIC_ONE_IMAGE)_DOCKERS = $(filter $(ASPEED_BMC_EMBEDDED_DOCKERS), $(SONIC_INSTALL_DOCKER_IMAGES))
SONIC_INSTALLERS += $(SONIC_ONE_IMAGE)

####################################
# Internal changes below this line #
####################################
