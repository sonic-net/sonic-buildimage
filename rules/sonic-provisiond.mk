# sonic-provisiond (SONiC chassis module provisioning daemon) Debian package

# SONIC_PROVISIOND_PY3 package

SONIC_PROVISIOND_PY3 = sonic_provisiond-1.0-py3-none-any.whl
$(SONIC_PROVISIOND_PY3)_SRC_PATH = $(SRC_PATH)/sonic-platform-daemons/sonic-provisiond
$(SONIC_PROVISIOND_PY3)_DEPENDS = $(SONIC_PY_COMMON_PY3)
$(SONIC_PROVISIOND_PY3)_PYTHON_VERSION = 3
SONIC_PYTHON_WHEELS += $(SONIC_PROVISIOND_PY3)
