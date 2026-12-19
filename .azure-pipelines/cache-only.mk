# Loaded after slave.mk by .azure-pipelines/official-build-cache.yml only:
#
#   make SONIC_BUILD_VARS=--file=.azure-pipelines/cache-only.mk target/<installer>
#
# That pipeline refreshes the dpkg cache read by PR builds. slave.mk saves
# packages, wheels, files and docker images into the cache, but never loads a
# rootfs or an installer image from it. Keep every prerequisite of the
# requested installer, so each of those outputs is built and saved exactly as
# in a full build, and replace only the recipes that assemble the rootfs and
# the installer image. This also skips the rootfs SAVE_CACHE, which nothing
# loads. GNU make reports each replaced recipe with an "overriding recipe"
# warning; those warnings are expected.

ifeq ($(filter slave.mk,$(MAKEFILE_LIST)),)
$(error cache-only.mk must be loaded after slave.mk)
endif

$(addprefix $(TARGET_PATH)/,$(SONIC_RFS_TARGETS) $(SONIC_INSTALLERS)):
	@echo "Cache-only build: skip assembling $@"
