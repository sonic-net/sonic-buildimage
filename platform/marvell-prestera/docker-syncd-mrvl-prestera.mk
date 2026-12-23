# docker image for mrvl syncd

DOCKER_SYNCD_PLATFORM_CODE = mrvl-prestera
include $(PLATFORM_PATH)/../template/docker-syncd-trixie.mk

$(DOCKER_SYNCD_BASE)_DEPENDS += $(SYNCD)
$(DOCKER_SYNCD_BASE)_DEPENDS += $(MRVL_SAI)

$(DOCKER_SYNCD_BASE)_DBG_DEPENDS += $(SYNCD_DBG) \
                                $(LIBSWSSCOMMON_DBG) \
                                $(LIBSAIMETADATA_DBG) \
                                $(LIBSAIREDIS_DBG)

$(DOCKER_SYNCD_BASE)_VERSION = 1.0.0
$(DOCKER_SYNCD_BASE)_PACKAGE_NAME = syncd
$(DOCKER_SYNCD_BASE)_MACHINE = marvell-prestera

$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /host/warmboot:/var/warmboot
$(DOCKER_SYNCD_BASE)_RUN_OPT += --cap-add=IPC_LOCK
$(DOCKER_SYNCD_BASE)_RUN_OPT += --device-cgroup-rule='a *:* rwm'
$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /dev/mvdma:/dev/mvdma:rw
$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /dev/mvDmaDrv:/dev/mvDmaDrv:rw
$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /dev/mvIntDrv:/dev/mvIntDrv:rw
$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /dev/mvMbusDrv:/dev/mvMbusDrv:rw
$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /sys/bus/pci:/sys/bus/pci:rw
$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /sys/class/net:/sys/class/net:rw
$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /sys/devices:/sys/devices:rw
$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /sys/firmware/devicetree:/sys/firmware/devicetree:ro
