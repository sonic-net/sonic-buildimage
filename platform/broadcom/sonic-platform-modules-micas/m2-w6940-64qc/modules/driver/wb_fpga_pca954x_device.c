#include <linux/module.h>
#include <linux/io.h>
#include <linux/i2c.h>
#include <linux/device.h>
#include <linux/delay.h>
#include <linux/platform_device.h>

#include <fpga_i2c.h>
#include <wb_bsp_kernel_debug.h>

#define FPGA_INTERNAL_PCA9548 (1)
#define FPGA_EXTERNAL_PCA9548 (2)

/* Use the wb_bsp_kernel_debug header file must define debug variable */
static int debug = 0;

module_param(debug, int, S_IRUGO | S_IWUSR);

#define WB_FPGA_INTERNAL_9548(_var, _bus, _addr, _base) \
static fpga_pca954x_device_t _var = { \
    .i2c_bus = (_bus), \
    .i2c_addr = (_addr), \
    .pca9548_base_nr = (_base), \
    .fpga_9548_flag = FPGA_INTERNAL_PCA9548, \
    .fpga_9548_reset_flag = 0, \
}

#define WB_FPGA_EXTERNAL_9548(_var, _bus, _addr, _base) \
static fpga_pca954x_device_t _var = { \
    .i2c_bus = (_bus), \
    .i2c_addr = (_addr), \
    .pca9548_base_nr = (_base), \
    .fpga_9548_flag = FPGA_EXTERNAL_PCA9548, \
    .fpga_9548_reset_flag = 1, \
}

/* 解析告警：
 * CPLD controller cpld扩展i2c master1_fpga_ctrl1: func_mode cannot be inferred without matching CPLD protocol
 * CPLD controller cpld扩展i2c master1_fpga_ctrl1: cpld_index is required to resolve its device node
 * CPLD controller cpld扩展i2c master4_fpga_ctrl4: func_mode cannot be inferred without matching CPLD protocol
 * CPLD controller cpld扩展i2c master4_fpga_ctrl4: cpld_index is required to resolve its device node
 * CPLD controller cpld扩展i2c master2_fpga_ctrl2: func_mode cannot be inferred without matching CPLD protocol
 * CPLD controller cpld扩展i2c master2_fpga_ctrl2: cpld_index is required to resolve its device node
 * CPLD controller cpld扩展i2c master3_fpga_ctrl3: func_mode cannot be inferred without matching CPLD protocol
 * CPLD controller cpld扩展i2c master3_fpga_ctrl3: cpld_index is required to resolve its device node
 * device psu1_eeprom: EEPROM model is required (e.g. 24c02/24c04/24c64)
 * device psu2_eeprom: EEPROM model is required (e.g. 24c02/24c04/24c64)
 * device fan1_eeprom: EEPROM model is required (e.g. 24c02/24c04/24c64)
 * device fan2_eeprom: EEPROM model is required (e.g. 24c02/24c04/24c64)
 * device fan3_eeprom: EEPROM model is required (e.g. 24c02/24c04/24c64)
 * device fan4_eeprom: EEPROM model is required (e.g. 24c02/24c04/24c64)
 * device mac_rc32312_eeprom_u118_m24128_brmn6tp: EEPROM model is required (e.g. 24c02/24c04/24c64)
 */

/* mux_cpld扩展i2c master1_c1_int_internal */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data0, 2, 0x79, 1000);
/* mux_cpld扩展i2c master1_c1_int_external */
WB_FPGA_EXTERNAL_9548(fpga_pca954x_device_data1, 1000, 0x76, 108);
/* mux_cpld扩展i2c master4_c4_int_internal */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data2, 3, 0x79, 1010);
/* mux_cpld扩展i2c master4_c4_int_external */
WB_FPGA_EXTERNAL_9548(fpga_pca954x_device_data3, 1010, 0x77, 116);
/* mux_cpld扩展i2c master2_c2_int_internal */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data4, 4, 0x79, 1020);
/* mux_cpld扩展i2c master2_c2_int_external */
WB_FPGA_EXTERNAL_9548(fpga_pca954x_device_data5, 1020, 0x77, 124);
/* mux_cpld扩展i2c master3_c3_0x77_internal */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data6, 5, 0x79, 1030);
/* mux_cpld扩展i2c master3_c3_0x77_external */
WB_FPGA_EXTERNAL_9548(fpga_pca954x_device_data7, 1030, 0x77, 132);
/* mux_mac_c4_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data8, 6, 0x79, 140);
/* mux_mac_c5_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data9, 7, 0x79, 148);
/* mux_mac_c6_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data10, 8, 0x79, 156);
/* mux_mac_c7_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data11, 9, 0x79, 164);
/* mux_mac_c8_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data12, 10, 0x70, 501);
/* mux_mac_c9_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data13, 11, 0x70, 505);
/* mux_mac_c10_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data14, 12, 0x70, 509);
/* mux_mac_c11_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data15, 13, 0x70, 513);
/* mux_mac_c12_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data16, 14, 0x70, 517);
/* mux_mac_c13_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data17, 15, 0x70, 521);
/* mux_mac_c14_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data18, 16, 0x70, 525);
/* mux_mac_c15_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data19, 17, 0x70, 529);
/* mux_mac_c16_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data20, 18, 0x70, 533);
/* mux_mac_c17_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data21, 19, 0x70, 537);
/* mux_mac_c18_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data22, 20, 0x70, 541);
/* mux_mac_c19_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data23, 21, 0x70, 545);
/* mux_mac_c20_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data24, 22, 0x70, 549);
/* mux_mac_c21_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data25, 23, 0x70, 553);
/* mux_mac_c22_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data26, 24, 0x70, 557);
/* mux_mac_c23_int */
WB_FPGA_INTERNAL_9548(fpga_pca954x_device_data27, 25, 0x70, 561);

struct i2c_board_info fpga_pca954x_device_info[] = {
    { .type = "wb_fpga_pca9541", .platform_data = &fpga_pca954x_device_data0, },
    { .type = "wb_fpga_pca9548", .platform_data = &fpga_pca954x_device_data1, },
    { .type = "wb_fpga_pca9541", .platform_data = &fpga_pca954x_device_data2, },
    { .type = "wb_fpga_pca9548", .platform_data = &fpga_pca954x_device_data3, },
    { .type = "wb_fpga_pca9541", .platform_data = &fpga_pca954x_device_data4, },
    { .type = "wb_fpga_pca9548", .platform_data = &fpga_pca954x_device_data5, },
    { .type = "wb_fpga_pca9541", .platform_data = &fpga_pca954x_device_data6, },
    { .type = "wb_fpga_pca9548", .platform_data = &fpga_pca954x_device_data7, },
    { .type = "wb_fpga_pca9548", .platform_data = &fpga_pca954x_device_data8, },
    { .type = "wb_fpga_pca9548", .platform_data = &fpga_pca954x_device_data9, },
    { .type = "wb_fpga_pca9548", .platform_data = &fpga_pca954x_device_data10, },
    { .type = "wb_fpga_pca9548", .platform_data = &fpga_pca954x_device_data11, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data12, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data13, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data14, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data15, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data16, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data17, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data18, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data19, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data20, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data21, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data22, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data23, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data24, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data25, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data26, },
    { .type = "wb_fpga_pca9544", .platform_data = &fpga_pca954x_device_data27, },
};

static int __init wb_fpga_pca954x_device_init(void)
{
    int i;
    struct i2c_adapter *adap;
    struct i2c_client *client;
    fpga_pca954x_device_t *fpga_pca954x_device_data;

    for (i = 0; i < ARRAY_SIZE(fpga_pca954x_device_info); i++) {
        fpga_pca954x_device_data = fpga_pca954x_device_info[i].platform_data;
        fpga_pca954x_device_info[i].addr = fpga_pca954x_device_data->i2c_addr;
        adap = i2c_get_adapter(fpga_pca954x_device_data->i2c_bus);
        if (adap == NULL) {
            fpga_pca954x_device_data->client = NULL;
            printk(KERN_ERR "get i2c bus %d adapter fail.\n", fpga_pca954x_device_data->i2c_bus);
            continue;
        }
        client = i2c_new_client_device(adap, &fpga_pca954x_device_info[i]);
        if (!client) {
            fpga_pca954x_device_data->client = NULL;
            printk(KERN_ERR "Failed to register fpga pca954x device %d at bus %d!\n",
                   fpga_pca954x_device_data->i2c_addr, fpga_pca954x_device_data->i2c_bus);
        } else {
            fpga_pca954x_device_data->client = client;
        }
        i2c_put_adapter(adap);
    }
    return 0;
}

static void __exit wb_fpga_pca954x_device_exit(void)
{
    int i;
    fpga_pca954x_device_t *fpga_pca954x_device_data;

    for (i = ARRAY_SIZE(fpga_pca954x_device_info) - 1; i >= 0; i--) {
        fpga_pca954x_device_data = fpga_pca954x_device_info[i].platform_data;
        if (fpga_pca954x_device_data->client) {
            i2c_unregister_device(fpga_pca954x_device_data->client);
            fpga_pca954x_device_data->client = NULL;
        }
    }
}

module_init(wb_fpga_pca954x_device_init);
module_exit(wb_fpga_pca954x_device_exit);
MODULE_DESCRIPTION("FPGA PCA954X Devices");
MODULE_LICENSE("GPL");
MODULE_AUTHOR("support");
