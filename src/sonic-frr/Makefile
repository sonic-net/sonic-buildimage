.ONESHELL:
SHELL = /bin/bash
.SHELLFLAGS += -e

MAIN_TARGET = $(FRR)
DERIVED_TARGET = $(FRR_PYTHONTOOLS) $(FRR_DBG) $(FRR_SNMP) $(FRR_SNMP_DBG)
STG_PATCHED_BRANCH = $(FRR_TAG)-patched
PATCHSET_SHA_FILE = ../.sonic-frr-patch-$(STG_PATCHED_BRANCH).sha1
SONIC_FRR_MODULE_FILES = \
	dplane_fpm_sonic/dplane_fpm_sonic.c \
	dplane_fpm_sonic/fpm_mac.c \
	dplane_fpm_sonic/fpm_mac.h \
	dplane_fpm_sonic/fpm_nhg.c \
	dplane_fpm_sonic/fpm_nhg.h
SONIC_FRR_TEST_FILES = \
	dplane_fpm_sonic/tests/fpm_mac_test.c \
	dplane_fpm_sonic/tests/fpm_mac_test.py
DPLANE_FPM_SONIC_TESTS = dplane_fpm_sonic/tests/test_fpm_nhg_gtest.cpp dplane_fpm_sonic/tests/main.cpp dplane_fpm_sonic/tests/stubs.c

# DEBEMAIL required by gpb dch
export DEBEMAIL := sonicproject@googlegroups.com

$(addprefix $(DEST)/, $(MAIN_TARGET)): $(DEST)/% :

	# Prepare source tree.

	pushd ./frr

	# Rebuild the patched branch only when it is missing or patch inputs changed.
	current_patch_hash=$$(cat ../patch/series ../patch/*.patch 2>/dev/null | sha1sum | awk '{print $$1}')
	recorded_patch_hash="$$(cat $(PATCHSET_SHA_FILE) 2>/dev/null || true)"
	patched_branch_exists=no
	if git rev-parse --verify --quiet "refs/heads/$(STG_PATCHED_BRANCH)" >/dev/null; then
		patched_branch_exists=yes
	fi
	if [[ "$$patched_branch_exists" == "no" || "$$current_patch_hash" != "$$recorded_patch_hash" ]]; then
		git fetch origin tag $(FRR_TAG)
		# Create a branch out of tag as stg needs a branch.
		# Prefix branch name with "build-" to avoid conflicts with tag name.
		git checkout -B build-$(FRR_TAG) refs/tags/$(FRR_TAG)
ifeq ($(CROSS_BUILD_ENVIRON), y)
		git reset --hard
endif
		if [[ "$$patched_branch_exists" == "yes" ]]; then
			stg branch --delete --force $(STG_PATCHED_BRANCH)
		fi
		stg branch --create $(STG_PATCHED_BRANCH) build-$(FRR_TAG)
		stg import -s ../patch/series
		gbp dch --ignore-branch --new-version=$(FRR_VERSION)-sonic-$(FRR_SUBVERSION) --dch-opt="--force-bad-version" --commit --git-author
		echo "$$current_patch_hash" > $(PATCHSET_SHA_FILE)
	else
		# Reuse existing patched branch.
		git checkout $(STG_PATCHED_BRANCH)
	fi

	# Copy the SONiC FRR module source files.
	cp $(addprefix ../,$(SONIC_FRR_MODULE_FILES)) zebra/
	cp $(addprefix ../,$(SONIC_FRR_TEST_FILES)) tests/zebra/

	# Copy the module unit tests next to the tree they build against.
	mkdir -p tests/sonic
	cp $(addprefix ../,$(DPLANE_FPM_SONIC_TESTS)) tests/sonic/

	# Clean artifacts in frr/debian directory from previous run.
	fakeroot debian/rules clean

	# Also remove the cmake/autoconf build directory to prevent stale compiled
	# binaries (e.g. lib/clippy) from a previous build against a different Python
	# version (e.g. bookworm/3.11 vs trixie/3.13) from being reused.
	rm -rf build/

	# Build the package.

	FRR_BUILD_PROFILES="pkg.frr.nortrlib"
ifeq ($(ENABLE_FRR_TCMALLOC), y)
	FRR_BUILD_PROFILES="$${FRR_BUILD_PROFILES},pkg.frr.tcmalloc"
endif

ifeq ($(CROSS_BUILD_ENVIRON), y)
	FRR_BUILD_PROFILES="$${FRR_BUILD_PROFILES},cross,nocheck"
	CFLAGS="-I $$CROSS_PERL_CORE_PATH" dpkg-buildpackage -rfakeroot -b -d -us -uc -P$${FRR_BUILD_PROFILES} -a$(CONFIGURED_ARCH) -j$(SONIC_CONFIG_MAKE_JOBS) --admindir $(SONIC_DPKG_ADMINDIR)
else
	dpkg-buildpackage -rfakeroot -b -us -uc -P$${FRR_BUILD_PROFILES} -j$(SONIC_CONFIG_MAKE_JOBS) --admindir $(SONIC_DPKG_ADMINDIR)
endif

ifeq ($(CROSS_BUILD_ENVIRON),)
	# Build and run the dplane NHG unit tests (googletest, following the
	# sonic-fib tests/ pattern) against the tree the package was just built
	# from (out-of-tree build dir: build/). The module sources compile as
	# C, the googletest cases as C++. Cross builds skip this: the test
	# binary must run on the build host.
	gcc -c -o build/test_fpm_nhg_fpm.o zebra/fpm_nhg.c -Ibuild -I. -Ilib
	gcc -c -o build/test_fpm_nhg_stubs.o tests/sonic/stubs.c -Ibuild -I. -Ilib
	g++ -std=gnu++17 -o build/test_fpm_nhg \
		tests/sonic/test_fpm_nhg_gtest.cpp tests/sonic/main.cpp \
		build/test_fpm_nhg_fpm.o build/test_fpm_nhg_stubs.o \
		-Ibuild -I. -Ilib \
		-Lbuild/lib/.libs -lfrr -ljson-c -lnexthopgroup \
		-lgtest -lpthread -lm
	LD_LIBRARY_PATH=build/lib/.libs build/test_fpm_nhg
endif

	popd
	mv $(DERIVED_TARGET) $* $(DEST)/

$(addprefix $(DEST)/, $(DERIVED_TARGET)): $(DEST)/% : $(DEST)/$(MAIN_TARGET)
