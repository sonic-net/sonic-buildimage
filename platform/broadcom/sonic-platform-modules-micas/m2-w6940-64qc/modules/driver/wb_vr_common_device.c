#include <linux/module.h>
#include <linux/io.h>
#include <linux/i2c.h>
#include <linux/device.h>
#include <linux/delay.h>
#include <linux/platform_device.h>

#include <wb_vr_common.h>
#include <wb_bsp_kernel_debug.h>

/* Use the wb_bsp_kernel_debug header file must define debug variable */
static int debug = 0;

module_param(debug, int, S_IRUGO | S_IWUSR);


static wb_vr_common_device_t wb_vr_common_device_data0 = {
    .i2c_bus  = 135,
    .i2c_addr = 0x70,
};

static wb_vr_common_device_t wb_vr_common_device_data1 = {
    .i2c_bus  = 135,
    .i2c_addr = 0x6e,
};

static wb_vr_common_device_t wb_vr_common_device_data2 = {
    .i2c_bus  = 135,
    .i2c_addr = 0x5e,
};

static wb_vr_common_device_t wb_vr_common_device_data3 = {
    .i2c_bus  = 135,
    .i2c_addr = 0x68,
};

static wb_vr_common_device_t wb_vr_common_device_data4 = {
    .i2c_bus  = 150,
    .i2c_addr = 0x40,
};

static wb_vr_common_device_t wb_vr_common_device_data5 = {
    .i2c_bus  = 151,
    .i2c_addr = 0x4d,
};

static wb_vr_common_device_t wb_vr_common_device_data6 = {
    .i2c_bus  = 152,
    .i2c_addr = 0x4d,
};

static wb_vr_common_device_t wb_vr_common_device_data7 = {
    .i2c_bus  = 153,
    .i2c_addr = 0x70,
};

static wb_vr_common_device_t wb_vr_common_device_data8 = {
    .i2c_bus  = 154,
    .i2c_addr = 0x70,
};

static void wb_vr_common_device_release(struct device *dev)
{
    return;
}


static struct platform_device vr_common_device[] = {
    {
        .name   = "wb-vr-common",
        .id = 1,
        .dev    = {
            .platform_data  = &wb_vr_common_device_data0,
            .release = wb_vr_common_device_release,
        },
    },
    {
        .name   = "wb-vr-common",
        .id = 2,
        .dev    = {
            .platform_data  = &wb_vr_common_device_data1,
            .release = wb_vr_common_device_release,
        },
    },
    {
        .name   = "wb-vr-common",
        .id = 3,
        .dev    = {
            .platform_data  = &wb_vr_common_device_data2,
            .release = wb_vr_common_device_release,
        },
    },
    {
        .name   = "wb-vr-common",
        .id = 4,
        .dev    = {
            .platform_data  = &wb_vr_common_device_data3,
            .release = wb_vr_common_device_release,
        },
    },
    {
        .name   = "wb-vr-common",
        .id = 5,
        .dev    = {
            .platform_data  = &wb_vr_common_device_data4,
            .release = wb_vr_common_device_release,
        },
    },
    {
        .name   = "wb-vr-common",
        .id = 6,
        .dev    = {
            .platform_data  = &wb_vr_common_device_data5,
            .release = wb_vr_common_device_release,
        },
    },
    {
        .name   = "wb-vr-common",
        .id = 7,
        .dev    = {
            .platform_data  = &wb_vr_common_device_data6,
            .release = wb_vr_common_device_release,
        },
    },
    {
        .name   = "wb-vr-common",
        .id = 8,
        .dev    = {
            .platform_data  = &wb_vr_common_device_data7,
            .release = wb_vr_common_device_release,
        },
    },
    {
        .name   = "wb-vr-common",
        .id = 9,
        .dev    = {
            .platform_data  = &wb_vr_common_device_data8,
            .release = wb_vr_common_device_release,
        },
    },
};

static int __init wb_vr_common_device_init(void)
{
    int i;
    int ret = 0;
    wb_vr_common_device_t *vr_common_device_data;

    DEBUG_VERBOSE("enter!\n");
    for (i = 0; i < ARRAY_SIZE(vr_common_device); i++) {
        vr_common_device_data = vr_common_device[i].dev.platform_data;
        ret = platform_device_register(&vr_common_device[i]);
        if (ret < 0) {
            vr_common_device_data->device_flag = -1; /* device register failed, set flag -1 */
            printk(KERN_ERR "wb-vr-common.%d register failed!\n", i + 1);
        } else {
            vr_common_device_data->device_flag = 0; /* device register suucess, set flag 0 */
        }
    }
    return 0;
}

static void __exit wb_vr_common_device_exit(void)
{
    int i;
    wb_vr_common_device_t *vr_common_device_data;

    DEBUG_VERBOSE("enter!\n");
    for (i = ARRAY_SIZE(vr_common_device) - 1; i >= 0; i--) {
        vr_common_device_data = vr_common_device[i].dev.platform_data;
        if (vr_common_device_data->device_flag == 0) { /* device register success, need unregister */
            platform_device_unregister(&vr_common_device[i]);
        }
    }
}

module_init(wb_vr_common_device_init);
module_exit(wb_vr_common_device_exit);
MODULE_DESCRIPTION("WB VR COMMON Devices");
MODULE_LICENSE("GPL");
MODULE_AUTHOR("support");
