ifeq ($(CONFIGURED_ARCH), arm64)
EXTRA_CFLAGS += -DDMA_MEM_MODE_PLATFORM
EXTRA_CFLAGS += -DHOST_IS_LE=1
endif

ifeq ($(CONFIGURED_ARCH), amd64)
EXTRA_CFLAGS += -DHOST_IS_LE=1
endif

EXTRA_CFLAGS += -DMCHIP_SIM=0

obj-m := dal.o
dal-y := dal_kernel.o dal_mpool.o
