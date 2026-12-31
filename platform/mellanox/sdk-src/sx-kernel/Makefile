.ONESHELL:
SHELL = /bin/bash
.SHELLFLAGS += -e -o pipefail

MAIN_TARGET = sx-kernel_1.mlnx.$(MLNX_SDK_DEB_VERSION)_$(CONFIGURED_ARCH).deb
SOURCE_TARGET = sx-kernel-dkms_1.mlnx.$(MLNX_SDK_DEB_VERSION)_all.deb
PACKAGE_NAME = sys_sdk
MLNX_SX_KERNEL_GITHUB_URL_BASE = $(MLNX_SDK_DRIVERS_GITHUB_URL)/archive/refs/heads
SX_KERNEL_CANONICAL_ROOT ?= $(CURDIR)
SX_KERNEL_CANONICAL_SOURCE = $(SX_KERNEL_CANONICAL_ROOT)$(if $(filter-out .,$(SX_KERNEL_SOURCE_SUBDIR)),/$(SX_KERNEL_SOURCE_SUBDIR))

$(addprefix $(DEST)/, $(SOURCE_TARGET)): $(DEST)/% : Makefile templates/control.j2
	workspace="$$(mktemp -d "$(abspath $(DEST))/.sx-kernel.XXXXXXXXXX")"
	trap 'rm -rf "$$workspace"' EXIT
	mkdir -p "$$workspace/extracted" "$$workspace/package/usr/src" "$$workspace/package/DEBIAN"
	if [ -n "$(MLNX_SDK_SOURCE_BASE_URL)" ]; then
		wget -c "$(MLNX_SDK_SOURCE_BASE_URL)/$(PACKAGE_NAME)-$(MLNX_SDK_VERSION)-$(MLNX_SDK_ISSU_VERSION).tar.gz" -O - | tar -xz -C "$$workspace/extracted"
		source_root="$(PACKAGE_NAME)-$(MLNX_SDK_VERSION)-$(MLNX_SDK_ISSU_VERSION)"
		if [ -f "$$workspace/extracted/CMakeLists.txt" ]; then
			source_root=.
		fi
		export SX_KERNEL_MODULE_ROOT=sxd_kernel/drivers/net
	else
		wget -c "$(MLNX_SX_KERNEL_GITHUB_URL_BASE)/$(MLNX_SDK_VERSION).zip" -O "$$workspace/$(MLNX_SDK_VERSION).zip"
		unzip "$$workspace/$(MLNX_SDK_VERSION).zip" -d "$$workspace/extracted"
		source_root="Spectrum-SDK-Drivers-$(MLNX_SDK_VERSION)"
		export SX_KERNEL_MODULE_ROOT=drivers/net
	fi
	export SX_KERNEL_VERSION="1.mlnx.$(MLNX_SDK_DEB_VERSION)"
	source_dir="$$workspace/package/usr/src/sx-kernel-$$SX_KERNEL_VERSION/$$source_root"
	archive_dir="$$workspace/extracted/$$source_root"
	mkdir -p "$$source_dir"
	if [ "$$SX_KERNEL_MODULE_ROOT" = sxd_kernel/drivers/net ]; then
		mkdir -p "$$source_dir/cmake" "$$source_dir/sx_sdk_build"
		cp -a "$$archive_dir/CMakeLists.txt" "$$archive_dir/sxd_kernel" "$$source_dir/"
		sed -i -e '/"See wiki:/d' -e '/^# Coverity commands/,/^## CPack general parameters/{ /^## CPack general parameters/!d; }' "$$source_dir/CMakeLists.txt"
		cp -a "$$archive_dir/cmake/"{options.cmake,cmake_uninstall.sh.in,cpack_ignore,postinst,postinst_dev,prerm} "$$source_dir/cmake/"
		cp -a "$$archive_dir/sx_sdk_build/"{uninstall_sx_sdk.sh,sdk_file_list.sh,remove_legacy_vpi.sh} "$$source_dir/sx_sdk_build/"
	else
		cp -a "$$archive_dir/." "$$source_dir/"
	fi
	rm -rf "$$source_dir/builds/cmake"
	j2 templates/control.j2 > "$$workspace/package/DEBIAN/control"
	dpkg-deb --root-owner-group --build "$$workspace/package" "$@"

$(addprefix $(DEST)/, $(MAIN_TARGET)): $(DEST)/% : Makefile $(wildcard templates/*.j2)
	workspace="$$(mktemp -d)"
	trap 'sudo rm -rf "$$workspace"' EXIT
	export SX_KERNEL_VERSION="1.mlnx.$(MLNX_SDK_DEB_VERSION)"
	export SX_KERNEL_ARCH="$(CONFIGURED_ARCH)" SX_KERNEL_JOBS="$(SONIC_CONFIG_MAKE_JOBS)"
	export SX_KERNEL_CANONICAL_ROOT="$(SX_KERNEL_CANONICAL_ROOT)"
	export SX_KERNEL_OUTPUT="$$workspace/$(MAIN_TARGET)"
	source_dir="/usr/src/sx-kernel-$$SX_KERNEL_VERSION"
	export SX_KERNEL_SOURCE_SUBDIR=.
	if [ ! -f "$$source_dir/CMakeLists.txt" ]; then
		export SX_KERNEL_SOURCE_SUBDIR="$$(basename "$$source_dir"/*)"
		source_dir="$$source_dir/$$SX_KERNEL_SOURCE_SUBDIR"
	fi
	if [ -d "$$source_dir/sxd_kernel" ]; then
		export SX_KERNEL_MODULE_ROOT=sxd_kernel/drivers/net
	else
		export SX_KERNEL_MODULE_ROOT=drivers/net
	fi
	build_source="$$workspace/src/sx-kernel-$$SX_KERNEL_VERSION"
	mkdir -p "$$build_source/.sonic-dkms" "$$workspace/dkms" "$$workspace/modules"
	cp -a "$$source_dir/." "$$build_source/"
	cp Makefile "$$build_source/.sonic-dkms/Makefile"
	j2 templates/dkms.conf.j2 > "$$build_source/dkms.conf"
	j2 templates/dkms-package.sh.j2 > "$$build_source/.sonic-dkms/package"
	chmod +x "$$build_source/.sonic-dkms/package"
	case "$(CONFIGURED_ARCH)" in
		amd64) dkms_arch=x86_64; export SX_KERNEL_KERNEL_ARCH=x86 ;;
		arm64) dkms_arch=aarch64; export SX_KERNEL_KERNEL_ARCH=arm64 ;;
	esac
	headers="$$(readlink -f "/lib/modules/$(KVERSION)/build")"
	export sign_file=/dev/null DKMS_DIRECTIVE_SIGN_FILE=sign_file=/dev/null TMPDIR="$$workspace"
	sudo -E dkms build -m sx-kernel -v "$$SX_KERNEL_VERSION" --force \
		--sourcetree "$$workspace/src" --dkmstree "$$workspace/dkms" --installtree "$$workspace/modules" \
		--kernelsourcedir "$$headers" --config "$$headers/.config" \
		-k "$(KVERSION)" -a "$$dkms_arch" -j "$${SX_KERNEL_JOBS:-1}"
	cp "$$SX_KERNEL_OUTPUT" "$@"

.PHONY: dkms-build dkms-package

dkms-build:
	export KCFLAGS="$${KCFLAGS:+$${KCFLAGS} }-ffile-prefix-map=$(CURDIR)=$(SX_KERNEL_CANONICAL_SOURCE)"
	cmake -B builds/cmake -DCMAKE_SYSTEM_VERSION="$(KVERSION)" \
		-DOS_ARCH="$(SX_KERNEL_KERNEL_ARCH)" -DMODULES_PATH="/lib/modules/$(KVERSION)" \
		-DSX_KERNEL_MODULE_BUILD_PATH="$(KERNEL_SOURCE_DIR)" \
		-DSKIP_DEPMOD_IN_INSTALL_PHASE=on -DSKIP_UNINSTALL_INSTALL_DEPENDENCY=on \
		-DKERNEL_ONLY=ON
	cmake --build builds/cmake -j"$${SX_KERNEL_JOBS:-1}"

dkms-package:
	if [ "$(SX_KERNEL_MODULE_ROOT)" = sxd_kernel/drivers/net ]; then
		helper=builds/cmake/cmake/cmake_uninstall.sh
		original="install_manifest=\"$(CURDIR)/builds/cmake/install_manifest.txt\""
		replacement="install_manifest=\"$(SX_KERNEL_CANONICAL_SOURCE)/builds/cmake/install_manifest.txt\""
		awk -v original="$$original" -v replacement="$$replacement" \
			'$$0 == original { $$0 = replacement } { print }' \
			"$$helper" > "$$helper.tmp"
		chmod --reference="$$helper" "$$helper.tmp"
		mv "$$helper.tmp" "$$helper"
	fi
	(cd builds/cmake && cpack -G DEB)
	cp builds/cmake/sx-kernel_*_"$(SX_KERNEL_ARCH)".deb "$(SX_KERNEL_OUTPUT)"
