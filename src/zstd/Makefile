.ONESHELL:
SHELL = /bin/bash
.SHELLFLAGS += -e

MAIN_TARGET = $(ZSTD_DECOMPRESS)

# musl-gcc is host-only. CROSS_BLDENV slaves stay amd64 and need
# musl-dev:$arch (aarch64-linux-musl-gcc / arm-linux-musleabihf-gcc).
ifeq ($(CROSS_BUILD_ENVIRON),y)
ifeq ($(CONFIGURED_ARCH),arm64)
ZSTD_CC = aarch64-linux-musl-gcc
else ifeq ($(CONFIGURED_ARCH),armhf)
ZSTD_CC = arm-linux-musleabihf-gcc
else
$(error Unsupported CONFIGURED_ARCH=$(CONFIGURED_ARCH) for musl zstd)
endif
else
ZSTD_CC = musl-gcc
endif

$(addprefix $(DEST)/, $(MAIN_TARGET)): $(DEST)/% :
	rm -rf ./zstd
	git clone --depth 1 --branch v$(ZSTD_VERSION) https://github.com/facebook/zstd.git
	pushd ./zstd

	CC=$(ZSTD_CC) \
	MOREFLAGS="-static -no-pie" \
	CFLAGS="-O2 -s -ffunction-sections -fdata-sections -flto" \
	LDFLAGS="-Wl,--gc-sections -flto" \
	make -C programs zstd-decompress

	cp programs/zstd-decompress $(DEST)/$(MAIN_TARGET)
