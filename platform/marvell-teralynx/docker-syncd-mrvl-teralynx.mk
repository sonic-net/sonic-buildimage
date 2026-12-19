# docker image for marvell-teralynx syncd

DOCKER_SYNCD_PLATFORM_CODE = mrvl-teralynx
include $(PLATFORM_PATH)/../template/docker-syncd-trixie.mk

$(DOCKER_SYNCD_BASE)_DEPENDS += $(SYNCD) $(PYTHON_SDK_API) $(MRVL_TERALYNX_LIBSAI) $(MRVL_TERALYNX_SHELL)
$(DOCKER_SYNCD_BASE)_DEPENDS += $(LIBOR_TOOLS)

$(DOCKER_SYNCD_BASE)_DBG_DEPENDS += $(SYNCD_DBG) \
                                $(LIBSWSSCOMMON_DBG) \
                                $(LIBSAIMETADATA_DBG) \
                                $(LIBSAIREDIS_DBG)

$(DOCKER_SYNCD_BASE)_VERSION = 1.0.0
$(DOCKER_SYNCD_BASE)_PACKAGE_NAME = syncd
$(DOCKER_SYNCD_BASE)_MACHINE = marvell-teralynx
$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /var/run/docker-syncd:/var/run/syncd
$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /usr/share/sonic/device/x86_64-marvell_common:/usr/share/sonic/device/x86_64-marvell_common:ro
$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /usr/share/sonic/templates/buffers_config.j2:/usr/share/sonic/templates/buffers_config.j2:ro
$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /usr/share/sonic/templates/qos_config.j2:/usr/share/sonic/templates/qos_config.j2:ro
$(DOCKER_SYNCD_BASE)_RUN_OPT += --device=/dev/ipd0:/dev/ipd0:rw
