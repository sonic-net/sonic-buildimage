include $(PLATFORM_PATH)/platform-modules-ast-evb.mk
include $(PLATFORM_PATH)/platform-modules-nexthop.mk
include $(PLATFORM_PATH)/nvidia-platform-utils.mk
include $(PLATFORM_PATH)/platform-modules-nvidia-bmc.mk
include $(PLATFORM_PATH)/../nexthop-common/sonic-platform-nexthop-utils-wheel.mk
include $(PLATFORM_PATH)/aspeed-platform-services.mk
include $(PLATFORM_PATH)/nvidia-hw-mgmt.mk
include $(PLATFORM_PATH)/platform-modules-arista.mk
include $(PLATFORM_PATH)/platform-modules-nokia.mk
include platform/aspeed/platform-modules-micas.mk
include $(PLATFORM_PATH)/recipes/mctp.mk
include $(PLATFORM_PATH)/recipes/pldm-fw-cli.mk
include $(PLATFORM_PATH)/recipes/aspeed-app.mk
include $(PLATFORM_PATH)/recipes/ispvme.mk
include $(PLATFORM_PATH)/one-image.mk
include $(PLATFORM_PATH)/recipes/installer-tftp.mk

SONIC_ALL += $(SONIC_ONE_IMAGE)
