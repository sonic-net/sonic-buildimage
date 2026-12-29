#include <linux/module.h>
#include <linux/io.h>
#include <linux/device.h>
#include <linux/delay.h>
#include <linux/platform_device.h>

#include <fpga_i2c.h>
#include <wb_bsp_kernel_debug.h>

/* Use the wb_bsp_kernel_debug header file must define debug variable */
static int debug = 0;

module_param(debug, int, S_IRUGO | S_IWUSR);

#define WB_I2C_BUS_DEVICE_CFG(_var, _adap, _base, _buf_len, _buf_offset, _dev, _func_mode, _reset_addr, _reset_on) \
static fpga_i2c_bus_device_t _var = { \
    .adap_nr                 = (_adap), \
    .i2c_timeout             = 3000, \
    .i2c_scale               = ((_base) + 0x0), \
    .i2c_filter              = ((_base) + 0x4), \
    .i2c_stretch             = ((_base) + 0x8), \
    .i2c_ext_9548_exits_flag = ((_base) + 0xc), \
    .i2c_ext_9548_addr       = ((_base) + 0x10), \
    .i2c_ext_9548_chan       = ((_base) + 0x14), \
    .i2c_in_9548_chan        = ((_base) + 0x18), \
    .i2c_slave               = ((_base) + 0x1c), \
    .i2c_reg                 = ((_base) + 0x20), \
    .i2c_reg_len             = ((_base) + 0x30), \
    .i2c_data_len            = ((_base) + 0x34), \
    .i2c_ctrl                = ((_base) + 0x38), \
    .i2c_status              = ((_base) + 0x3c), \
    .i2c_err_vec             = ((_base) + 0x48), \
    .i2c_data_buf            = ((_base) + (_buf_offset)), \
    .i2c_data_buf_len        = (_buf_len), \
    .dev_name                = (_dev), \
    .i2c_scale_value         = 0x4e, \
    .i2c_filter_value        = 0x7c, \
    .i2c_stretch_value       = 0x7c, \
    .i2c_func_mode           = (_func_mode), \
    .i2c_adap_reset_flag     = 1, \
    .i2c_reset_addr          = (_reset_addr), \
    .i2c_reset_on            = (_reset_on), \
    .i2c_reset_off           = 0x00000000, \
    .i2c_rst_delay_b         = 0, \
    .i2c_rst_delay           = 1, \
    .i2c_rst_delay_a         = 1, \
}



#define WB_FPGA_I2C_PLATFORM_DEV(_id, _pdata) \
    { \
        .name   = "wb-fpga-i2c", \
        .id = (_id), \
        .dev    = { \
            .platform_data  = (_pdata), \
            .release        = wb_fpga_i2c_bus_device_release, \
        }, \
    }

static void wb_fpga_i2c_bus_device_release(struct device *dev)
{
    return;
}

WB_I2C_BUS_DEVICE_CFG(cpld_i2c_master1_fpga_ctrl1_i2c_bus_device_data, 2, 0x00, 256, 0x100, "/dev/cpld20", 6, 0x7c, 0x00000001);
WB_I2C_BUS_DEVICE_CFG(cpld_i2c_master4_fpga_ctrl4_i2c_bus_device_data, 3, 0x00, 256, 0x100, "/dev/cpld23", 6, 0x7c, 0x00000001);
WB_I2C_BUS_DEVICE_CFG(cpld_i2c_master2_fpga_ctrl2_i2c_bus_device_data, 4, 0x00, 256, 0x100, "/dev/cpld21", 6, 0x7c, 0x00000001);
WB_I2C_BUS_DEVICE_CFG(cpld_i2c_master3_fpga_ctrl3_i2c_bus_device_data, 5, 0x00, 256, 0x100, "/dev/cpld22", 6, 0x7c, 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl4_i2c_bus_device_data, 6, 0x1400, 0x80, 0x80, "/dev/fpga0", 3, (0x1400 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl5_i2c_bus_device_data, 7, 0x1500, 0x80, 0x80, "/dev/fpga0", 3, (0x1500 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl6_i2c_bus_device_data, 8, 0x1800, 0x80, 0x80, "/dev/fpga0", 3, (0x1800 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl7_i2c_bus_device_data, 9, 0x1900, 0x80, 0x80, "/dev/fpga0", 3, (0x1900 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl8_i2c_bus_device_data, 10, 0x2000, 0x80, 0x80, "/dev/fpga0", 3, (0x2000 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl9_i2c_bus_device_data, 11, 0x2100, 0x80, 0x80, "/dev/fpga0", 3, (0x2100 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl10_i2c_bus_device_data, 12, 0x2200, 0x80, 0x80, "/dev/fpga0", 3, (0x2200 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl11_i2c_bus_device_data, 13, 0x2300, 0x80, 0x80, "/dev/fpga0", 3, (0x2300 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl12_i2c_bus_device_data, 14, 0x2400, 0x80, 0x80, "/dev/fpga0", 3, (0x2400 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl13_i2c_bus_device_data, 15, 0x2500, 0x80, 0x80, "/dev/fpga0", 3, (0x2500 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl14_i2c_bus_device_data, 16, 0x2600, 0x80, 0x80, "/dev/fpga0", 3, (0x2600 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl15_i2c_bus_device_data, 17, 0x2700, 0x80, 0x80, "/dev/fpga0", 3, (0x2700 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl16_i2c_bus_device_data, 18, 0x2800, 0x80, 0x80, "/dev/fpga0", 3, (0x2800 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl17_i2c_bus_device_data, 19, 0x2900, 0x80, 0x80, "/dev/fpga0", 3, (0x2900 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl18_i2c_bus_device_data, 20, 0x2A00, 0x80, 0x80, "/dev/fpga0", 3, (0x2A00 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl19_i2c_bus_device_data, 21, 0x2B00, 0x80, 0x80, "/dev/fpga0", 3, (0x2B00 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl20_i2c_bus_device_data, 22, 0x2C00, 0x80, 0x80, "/dev/fpga0", 3, (0x2C00 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl21_i2c_bus_device_data, 23, 0x2D00, 0x80, 0x80, "/dev/fpga0", 3, (0x2D00 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl22_i2c_bus_device_data, 24, 0x2E00, 0x80, 0x80, "/dev/fpga0", 3, (0x2E00 + 0x7c), 0x00000001);
WB_I2C_BUS_DEVICE_CFG(mac_fpga_ctrl23_i2c_bus_device_data, 25, 0x2F00, 0x80, 0x80, "/dev/fpga0", 3, (0x2F00 + 0x7c), 0x00000001);

static struct platform_device fpga_i2c_bus_device[] = {
    WB_FPGA_I2C_PLATFORM_DEV(0, &cpld_i2c_master1_fpga_ctrl1_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(1, &cpld_i2c_master4_fpga_ctrl4_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(2, &cpld_i2c_master2_fpga_ctrl2_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(3, &cpld_i2c_master3_fpga_ctrl3_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(4, &mac_fpga_ctrl4_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(5, &mac_fpga_ctrl5_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(6, &mac_fpga_ctrl6_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(7, &mac_fpga_ctrl7_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(8, &mac_fpga_ctrl8_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(9, &mac_fpga_ctrl9_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(10, &mac_fpga_ctrl10_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(11, &mac_fpga_ctrl11_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(12, &mac_fpga_ctrl12_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(13, &mac_fpga_ctrl13_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(14, &mac_fpga_ctrl14_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(15, &mac_fpga_ctrl15_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(16, &mac_fpga_ctrl16_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(17, &mac_fpga_ctrl17_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(18, &mac_fpga_ctrl18_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(19, &mac_fpga_ctrl19_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(20, &mac_fpga_ctrl20_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(21, &mac_fpga_ctrl21_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(22, &mac_fpga_ctrl22_i2c_bus_device_data),
    WB_FPGA_I2C_PLATFORM_DEV(23, &mac_fpga_ctrl23_i2c_bus_device_data),
};

static int __init wb_fpga_i2c_bus_device_init(void)
{
    int i;
    int ret = 0;
    fpga_i2c_bus_device_t *fpga_i2c_bus_device_data;

    for (i = 0; i < ARRAY_SIZE(fpga_i2c_bus_device); i++) {
        fpga_i2c_bus_device_data = fpga_i2c_bus_device[i].dev.platform_data;
        ret = platform_device_register(&fpga_i2c_bus_device[i]);
        if (ret < 0) {
            fpga_i2c_bus_device_data->device_flag = -1;
            printk(KERN_ERR "wb-fpga-i2c.%d register failed!\n", i + 1);
        } else {
            fpga_i2c_bus_device_data->device_flag = 0;
        }
    }
    return 0;
}

static void __exit wb_fpga_i2c_bus_device_exit(void)
{
    int i;
    fpga_i2c_bus_device_t *fpga_i2c_bus_device_data;

    for (i = ARRAY_SIZE(fpga_i2c_bus_device) - 1; i >= 0; i--) {
        fpga_i2c_bus_device_data = fpga_i2c_bus_device[i].dev.platform_data;
        if (fpga_i2c_bus_device_data->device_flag == 0) {
            platform_device_unregister(&fpga_i2c_bus_device[i]);
        }
    }
}

module_init(wb_fpga_i2c_bus_device_init);
module_exit(wb_fpga_i2c_bus_device_exit);
MODULE_DESCRIPTION("FPGA I2C Devices");
MODULE_LICENSE("GPL");
MODULE_AUTHOR("support");
