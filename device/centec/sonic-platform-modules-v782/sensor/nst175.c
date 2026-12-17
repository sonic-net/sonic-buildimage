// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * nst175.c - Part of sensors, Linux kernel modules for hardware monitoring
 * Author: pans <mapanshu@sdnware.com>
 * Copyright 2025-2025, YunRong Networks (Suzhou) Co., Ltd.
 *
 */

#include <linux/module.h>
#include <linux/init.h>
#include <linux/slab.h>
#include <linux/jiffies.h>
#include <linux/i2c.h>
#include <linux/hwmon.h>
#include <linux/hwmon-sysfs.h>
#include <linux/err.h>
#include <linux/mutex.h>

/* Addresses to scan */
static const unsigned short normal_i2c[] = { 0x48, 0x49, 0x4a, 0x4b,
						I2C_CLIENT_END };

/* The NST175 registers */
#define NST175_REG_TEMP		0x00
#define NST175_REG_CONF		0x01
#define NST175_REG_TEMP_HYST	0x02
#define NST175_REG_TEMP_CRIT	0x03
#define NST175_REG_DEV_ID	0x07
#define NST175_DEV_ID   0xa1

enum temp_index {
	t_input = 0,
	t_crit,
	t_hyst,
	t_num_temp
};

static const u8 temp_regs[t_num_temp] = {
	[t_input] = NST175_REG_TEMP,
	[t_crit] = NST175_REG_TEMP_CRIT,
	[t_hyst] = NST175_REG_TEMP_HYST,
};

/* Each client has this additional data */
struct nst175_data {
	struct i2c_client	*client;
	struct mutex		update_lock;
	char			valid;
	unsigned long		last_updated;	/* In jiffies */
	int			temp[t_num_temp]; /* index using temp_index */
	u8			alarms;
};

/* straight from the datasheet */
#define NST175_TEMP_MIN (-55000)
#define NST175_TEMP_MAX 125000

/*
 * In the temperature registers, we only care high 8 bit.
 */
static inline u16 NST175_ENCODE_TEMP(int value)
{
    u16 tmpr;
    /* positive tmpr data */
    if (value > 0) 
    {
        tmpr = value<<8;
    }
    /* negtive tmpr data */
    else                   
    {
        tmpr = (value + 256) << 8;
    }
    return tmpr;
}

static inline int NST175_DECODE_TEMP(s16 value)
{
    s16 tmpr;
    /* positive tmpr data */
    if ((value&0x8000) == 0)  
    {
        tmpr = value>>8;
    }
    /* negtive tmpr data */
    else                   
    {
        tmpr = (value>>8)  - 256;
    }
    return tmpr;
}

/*
 * All registers are word-sized, except for the configuration and ID register.
 * The NST175 uses the high-byte first convention.
 */
static u16 nst175_read_value(struct i2c_client *client, u8 reg)
{
	if (reg == NST175_REG_CONF || reg == NST175_REG_DEV_ID)
		return i2c_smbus_read_byte_data(client, reg);
	else
		return i2c_smbus_read_word_swapped(client, reg);
}

static int nst175_write_value(struct i2c_client *client, u8 reg, u16 value)
{
	if (reg == NST175_REG_CONF || reg == NST175_REG_DEV_ID)
		return i2c_smbus_write_byte_data(client, reg, value);
	else
		return i2c_smbus_write_word_swapped(client, reg, value);
}

static struct nst175_data *nst175_update_device(struct device *dev)
{
	struct nst175_data *data = dev_get_drvdata(dev);
	struct i2c_client *client = data->client;
	int i;

	mutex_lock(&data->update_lock);

	if (time_after(jiffies, data->last_updated + HZ + HZ / 2)
	    || !data->valid)
    {
		dev_dbg(&client->dev, "Starting nst175 update\n");
		for (i = 0; i < t_num_temp; i++) 
        {
			data->temp[i] = NST175_DECODE_TEMP(nst175_read_value(client,temp_regs[i])) * 1000;
		}
        if(data->temp[t_input] >= data->temp[t_crit])
        {
            data->alarms = 1;
        }
        else
        {
           data->alarms = 0;
        }
        
		data->last_updated = jiffies;
		data->valid = 1;
	}

	mutex_unlock(&data->update_lock);

	return data;
}

/* sysfs stuff */

static ssize_t temp_show(struct device *dev, struct device_attribute *devattr,
			 char *buf)
{
	struct sensor_device_attribute *attr = to_sensor_dev_attr(devattr);
	struct nst175_data *data = nst175_update_device(dev);

	return sprintf(buf, "%d\n", data->temp[attr->index]);
}

static ssize_t temp_store(struct device *dev,
			  struct device_attribute *devattr, const char *buf,
			  size_t count)
{
	struct sensor_device_attribute *attr = to_sensor_dev_attr(devattr);
	struct nst175_data *data = dev_get_drvdata(dev);
	struct i2c_client *client = data->client;
	int nr = attr->index;
	long val;
	int err;

	err = kstrtol(buf, 10, &val);
	if (err)
		return err;

	val = clamp_val(val, NST175_TEMP_MIN, NST175_TEMP_MAX);
	val = val / 1000;
	mutex_lock(&data->update_lock);
	data->temp[nr] = val;
	nst175_write_value(client, temp_regs[nr], NST175_ENCODE_TEMP(val));
	mutex_unlock(&data->update_lock);
	return count;
}


static ssize_t alarm_show(struct device *dev, struct device_attribute *attr,
			  char *buf)
{
	struct nst175_data *data = nst175_update_device(dev);
	return sprintf(buf, "%u\n", data->alarms);
}

static SENSOR_DEVICE_ATTR_RO(temp1_input, temp, t_input);
static SENSOR_DEVICE_ATTR_RW(temp1_crit, temp, t_crit);
static SENSOR_DEVICE_ATTR_RW(temp1_crit_hyst, temp, t_hyst);
static SENSOR_DEVICE_ATTR_RO(temp1_crit_alarm, alarm, t_crit); /*index useless*/


static struct attribute *nst175_attrs[] = {
	&sensor_dev_attr_temp1_input.dev_attr.attr,
	&sensor_dev_attr_temp1_crit.dev_attr.attr,
	&sensor_dev_attr_temp1_crit_hyst.dev_attr.attr,
	&sensor_dev_attr_temp1_crit_alarm.dev_attr.attr,
	NULL
};
ATTRIBUTE_GROUPS(nst175);

/* Return 0 if detection is successful, -ENODEV otherwise */
static int nst175_detect(struct i2c_client *client, struct i2c_board_info *info)
{
	struct i2c_adapter *adapter = client->adapter;
	int value;

	if (!i2c_check_functionality(adapter, I2C_FUNC_SMBUS_BYTE_DATA))
		return -ENODEV;

	value = i2c_smbus_read_byte_data(client, NST175_REG_DEV_ID);
    if(value != NST175_DEV_ID)
    {
        return -ENODEV;
    }

    strlcpy(info->type, "nst175", I2C_NAME_SIZE);

	return 0;
}

static int nst175_probe(struct i2c_client *client)
{
	struct device *dev = &client->dev;
	struct device *hwmon_dev;
	struct nst175_data *data;

	data = devm_kzalloc(dev, sizeof(struct nst175_data), GFP_KERNEL);
	if (!data)
		return -ENOMEM;

	data->client = client;
	mutex_init(&data->update_lock);

	dev_info(&client->dev, "%s chip found\n", client->name);

	hwmon_dev = devm_hwmon_device_register_with_groups(dev, client->name,
							   data, nst175_groups);
	return PTR_ERR_OR_ZERO(hwmon_dev);
}

static const struct i2c_device_id nst175_id[] = {
	{ "nst175", 0 },
	{ }
};
MODULE_DEVICE_TABLE(i2c, nst175_id);

/* This is the driver that will be inserted */
static struct i2c_driver nst175_driver = {
	.class		= I2C_CLASS_HWMON,
	.driver = {
		.name	= "nst175",
	},
	.probe_new	= nst175_probe,
	.id_table	= nst175_id,
	.detect		= nst175_detect,
	.address_list	= normal_i2c,
};

module_i2c_driver(nst175_driver);

MODULE_AUTHOR("pans <mapanshu@sdnware.com>");
MODULE_DESCRIPTION("NST175 driver");
MODULE_LICENSE("GPL");
