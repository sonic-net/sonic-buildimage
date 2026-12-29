MAKEFILE_FILE_PATH = $(abspath $(lastword $(MAKEFILE_LIST)))
MODULES_DIR = $(abspath $(MAKEFILE_FILE_PATH)/../../../../common/modules)

EXTRA_CFLAGS+= -I$(MODULES_DIR)
EXTRA_CFLAGS+= -I$(MODULES_DIR)/include
EXTRA_CFLAGS+= -I$(MODULES_DIR)/../public/include

obj-m += wb_fpga_i2c_bus_device.o
obj-m += wb_fpga_pca954x_device.o
obj-m += wb_i2c_dev_device.o
obj-m += wb_i2c_mux_pca954x_device.o
obj-m += wb_indirect_dev_device.o
obj-m += wb_io_dev_device.o
obj-m += wb_pcie_dev_device.o
obj-m += wb_vr_common_device.o
obj-m += wb_wdt_device.o
