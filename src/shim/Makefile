.ONESHELL:
SHELL = /bin/bash
.SHELLFLAGS += -e

MAIN_TARGET = shim-unsigned_$(SHIM_VERSION)_$(CONFIGURED_ARCH).deb

$(addprefix $(DEST)/, $(MAIN_TARGET)): $(DEST)/% :
	rm -rf ./shim
	git clone --depth 1 --branch $(SHIM_DEBIAN_TAG) https://salsa.debian.org/efi-team/shim.git ./shim

	pushd ./shim
	patch -p1 < ../patch/sonic-no-vendor-cert.patch
	[ "$$(dpkg-parsechangelog -S Version)" = "$(SHIM_VERSION)" ]
ifeq ($(CROSS_BUILD_ENVIRON), y)
	dpkg-buildpackage -b -us -uc -a$(CONFIGURED_ARCH) -Pcross,nocheck -j$(SONIC_CONFIG_MAKE_JOBS) --admindir $(SONIC_DPKG_ADMINDIR)
else
	dpkg-buildpackage -b -us -uc -Pnocheck -j$(SONIC_CONFIG_MAKE_JOBS) --admindir $(SONIC_DPKG_ADMINDIR)
endif
	popd

	mv $* $(DEST)/
