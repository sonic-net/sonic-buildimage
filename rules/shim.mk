# shim from Debian's packaging, rebuilt without Debian's vendor certificate (src/shim/patch).
# Debian's shim embeds the Debian Secure Boot CA, so anything Debian signs would chain through it.
# Debian's packaging builds shim for amd64 and arm64 only.

SHIM_DEBIAN_TAG = debian/16.1-2_deb13u1
SHIM_VERSION = 16.1-2~deb13u1+sonic1
export SHIM_DEBIAN_TAG SHIM_VERSION

SHIM_UNSIGNED = shim-unsigned_$(SHIM_VERSION)_$(CONFIGURED_ARCH).deb
$(SHIM_UNSIGNED)_SRC_PATH = $(SRC_PATH)/shim
SONIC_MAKE_DEBS += $(SHIM_UNSIGNED)
