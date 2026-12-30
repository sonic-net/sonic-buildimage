from restful_util.restful_api import RestfulApiClient
from platform_util import exec_os_cmd, get_value, io_rd, dev_file_read
from plat_hal.baseutil import baseutil
import mmap
import os
import time
import sys
PY3K = sys.version_info >= (3, 0)
if PY3K:
    from time import monotonic as _time
else:
    from monotonic import monotonic as _time

PSU_NOT_PRESENCE = 0x01
PSU_POWER_LOSS = 0x02
PSU_FAN_FAULT = 0x04
PSU_VOL_FAULT = 0x08
PSU_CUR_FAULT = 0x10
PSU_PWR_FAULT = 0x20
PSU_TEMP_FAULT = 0x40

PSU_ERR_VALUE = -999999
PSU_MODEL = "AD151M12-1M7B"
PSU_HW_REV = "V1.10"

WB_LPC_0_IO_BASE = 0x700
PORT_BOARD_CPLD_I2C_BUS = 5
PORT_BOARD_CPLD_I2C_DEV = 0x30
FPGA_PCI_BUS = 1
FPGA_PCI_SLOT = 0
FPGA_PCI_FN = 0
FPGA_PCI_BAR = 0


def RestfulInfoUpdate():
    def decorator(func):
        def wrapper(self, *args, **kwargs):
            self.update_restful_info(func.__name__)
            return func(self, *args, **kwargs)
        return wrapper
    return decorator


class RestfulApi(RestfulApiClient):

    func_map = {
        "get_psu_total_number": "psu",
        "get_psu_info": "psu",
        "get_fan_total_number": "fan",
        "get_fan_rotor_number": "fan",
        "get_fan_info": "fan",
        "get_all_dcdc_sensors": "sensor",
        "get_dcdc_sensor_by_id": "sensor",
        "get_all_temp_sensors": "temp_sensor",
        "get_temp_sensor_by_id": "temp_sensor",
        "get_all_vol_sensors": "vol_sensor",
        "get_vol_sensor_by_id": "vol_sensor",
        "get_all_cur_sensors": "cur_sensor",
        "get_cur_sensor_by_id": "cur_sensor",
        "get_cpld_total_number": "fw",
        "get_cpld_by_id": "fw",
        "get_bmc_by_id": "bmc",
        "get_bmc_total_number": "fw",
        "get_sysled": "led",
    }

    def __init__(self, default_gap=3):
        self.gap = default_gap
        self.config = baseutil.get_config()
        self.eeprom_config = self.config.get("onie_e2", None)
        self.reboot_cause_config = self.config.get("reboot_cause", None)
        self.fpga_config = self.config.get("fpga_config", {})
        self.bios_config = self.config.get("bios_config", {})
        self.sw_config = self.config.get("switch_config", {})
        self.cpld_config = self.config.get("cpld_config", {})
        self.bmc_config = self.config.get("bmc_config", {})
        self.fan_config = self.config.get("fan_config", {})
        self.psu_config = self.config.get("psu_config", {})
        self.thermal_config = self.config.get("thermal_config", {})
        self.restful_ready = 0
        self.dcdc_sensors = None
        self.fans = None
        self.psus = None
        self.temp_sensors = None
        self.vol_sensors = None
        self.cur_sensors = None
        self.cplds = None
        self.bmc = None
        self.sysled = None
        self.temp_filter = {
            "temp0": "INLET_TEMP",
            "temp1": "OUTLET_TEMP",
            "temp2": "CPU_TEMP",
            "temp3": "PSU1_TEMP",
            "temp4": "PSU2_TEMP",
        }
        self.temp_name_map = {
            "INLET_TEMP": "temp0",
            "OUTLET_TEMP": "temp1",
            "CPU_TEMP": "temp2",
            "PSU1_TEMP": "temp3",
            "PSU2_TEMP": "temp4",
        }
        self.restful_update_map = {
            "psu": {
                "update_time": 0,
                "update_func": self.update_psus,
                "url": self.PsusUrl
            },
            "fan": {
                "update_time": 0,
                "update_func": self.update_fans,
                "url": self.FansUrl
            },
            "fw": {
                "update_time": 0,
                "update_func": self.update_firmwares,
                "url": self.FirmwaresUrl
            },
            "bmc": {
                "update_time": 0,
                "update_func": self.update_bmc,
                "url": self.BmcInfoUrl
            },
            "sensor": {
                "update_time": 0,
                "update_func": self.update_sensors,
                "url": self.SensorsUrl
            },
            "temp_sensor": {
                "update_time": 0,
                "update_func": self.update_temp_sensors,
                "url": self.TempSensorsUrl
            },
            "vol_sensor": {
                "update_time": 0,
                "update_func": self.update_vol_sensors,
                "url": self.VolSensorsUrl
            },
            "cur_sensor": {
                "update_time": 0,
                "update_func": self.update_cur_sensors,
                "url": self.CurSensorsUrl
            },
            "led": {
                "update_time": 0,
                "update_func": self.update_sysled,
                "url": self.LEDsUrl
            },
        }
        self.restful_err_str = ("ACCESS FAILED", "NA", "N/A")

    @staticmethod
    def _restful_success(payload):
        if not isinstance(payload, dict):
            return False
        message = str(payload.get('message', '')).strip().lower()
        status = str(payload.get('status', '')).strip().lower()
        code = payload.get('code', None)
        if code is not None and str(code) != '200':
            return False
        return message == 'ok' or status == 'ok'

    @staticmethod
    def _psu_output_value(outputs, key, field, factors):
        metric = outputs.get(key, {}) if isinstance(outputs, dict) else {}
        if not isinstance(metric, dict):
            return PSU_ERR_VALUE
        unit = str(metric.get('Unit', '')).upper()
        try:
            return float(metric.get(field, PSU_ERR_VALUE)) * factors.get(unit, 1)
        except (TypeError, ValueError):
            return PSU_ERR_VALUE

    @staticmethod
    def _sensor_value(data, *keys):
        for key in keys:
            if key in data:
                return data.get(key)
        return None

    @staticmethod
    def _temp_value(data, *keys):
        return RestfulApi._sensor_value(data, *keys)

    @staticmethod
    def _to_milli_celsius(value):
        try:
            return round(float(value) * 1000)
        except (TypeError, ValueError):
            return "N/A"

    def restful_check_ready(self):
        if self.restful_ready == 1:
            return True
        retry = 60
        while retry >= 0:
            tmp = self.get_request(self.HostnameUrl)
            if tmp is None:
                time.sleep(5)
                continue
            if self._restful_success(tmp):
                self.restful_ready = 1
                return True
        return False

    def update_restful_info(self, func_name):
        tmp = self.restful_update_map.get(self.func_map.get(func_name, None))
        if tmp is not None:
            last_time = tmp.get("update_time", 0)
            local_time = _time()
            func = tmp.get("update_func", None)
            url = tmp.get("url", None)
            if func is not None and local_time - last_time > self.gap:
                ret, data = self.restful_request(url)
                if ret:
                    func(data)
                    tmp["update_time"] = _time()

    def restful_request(self, url):
        try:
            tmp = self.get_request(url)
            if not self._restful_success(tmp):
                return False, None
            return True, tmp.get('data', None)
        except Exception as e:
            return False, None

    @staticmethod
    def _format_cpld_version(data):
        return "%02x%02x%02x%02x" % (data[1], data[2], data[3], data[0])

    @staticmethod
    def _cpld_str_to_int(value):
        return int(str(value).strip().replace("0X", "").replace("0x", ""), 16)

    def _read_cpu_module_cpld_version(self):
        try:
            data = []
            for offset in range(4):
                value = io_rd(WB_LPC_0_IO_BASE + offset)
                if not value:
                    return "N/A"
                data.append(self._cpld_str_to_int(value))
            return self._format_cpld_version(data)
        except Exception as e:
            return "N/A"

    def _read_port_board_cpld_version(self):
        try:
            data = []
            for offset in range(4):
                ret, output = exec_os_cmd("i2cget -f -y %d 0x%02x 0x%02x" %
                                          (PORT_BOARD_CPLD_I2C_BUS,
                                           PORT_BOARD_CPLD_I2C_DEV, offset))
                if ret != 0 or not output:
                    return "N/A"
                data.append(self._cpld_str_to_int(output))
            return self._format_cpld_version(data)
        except Exception as e:
            return "N/A"

    def update_bmc(self, val):
        try:
            if not isinstance(val, dict):
                self.bmc = None
                return
            self.bmc = {
                'bmc0': {
                    'alias': 'BMC',
                    'type': val.get('Flash', 'N/A'),
                    'board_version': val.get('Flash', 'N/A'),
                    'firmware_version': val.get('Version', 'N/A'),
                }
            }
        except Exception as e:
            self.bmc = None

    def update_firmwares(self, val):
        try:
            if not isinstance(val, dict):
                self.cplds = None
                return
            legacy_cplds = val.get('cpld', None)
            if legacy_cplds is not None:
                self.cplds = legacy_cplds
            else:
                bmc_cpld = val.get('BASE_CPLD', val.get('CPU_BOARD_CPLD')) or 'N/A'
                self.cplds = {
                    'cpld1': {
                        'alias': 'CPU_BOARD_CPLD',
                        'type': 'LCMXO3LF-4300C-5BG256C',
                        'firmware_version': str(bmc_cpld),
                    },
                    'cpld2': {
                        'alias': 'CPU_MODULE_CPLD',
                        'type': 'LCMXO3LF-2100C-5BG256C',
                        'firmware_version': self._read_cpu_module_cpld_version(),
                    },
                    'cpld3': {
                        'alias': 'PORT_BOARD_CPLD',
                        'type': 'LCMXO3LF-2100C-5BG256C',
                        'firmware_version': self._read_port_board_cpld_version(),
                    },
                }
        except Exception as e:
            self.cplds = None

    def update_sysled(self, val):
        try:
            self.sysled = val.get('sysled', None)
        except Exception as e:
            self.sysled = None

    def update_psus(self, val):
        try:
            if not isinstance(val, dict):
                self.psus = None
                return
            legacy_psus = val.get('psu', None)
            if legacy_psus is not None:
                self.psus = legacy_psus
                return

            voltage_factors = {'V': 1000, 'MV': 1}
            current_factors = {'A': 1000, 'MA': 1}
            power_factors = {'W': 1000000, 'MW': 1000, 'UW': 1}
            psus = {}
            for name, info in val.items():
                if not isinstance(name, str) or not name.lower().startswith('psu') or not isinstance(info, dict):
                    continue
                outputs = info.get('Outputs', {})
                if not isinstance(outputs, dict):
                    outputs = {}
                inputs = info.get('Inputs', {})
                if not isinstance(inputs, dict):
                    inputs = {}

                present = str(info.get('Present', 'yes')).strip().lower() not in ('no', 'false', '0')
                input_ok = bool(info.get('InputStatus', inputs.get('Status', True)))
                output_ok = bool(info.get('OutputStatus', outputs.get('Status', True)))

                status = 0
                if not present:
                    status |= 0x01
                if not input_ok:
                    status |= 0x02
                if not output_ok:
                    status |= 0x08

                airflow = str(info.get('AirFlow', '')).strip().upper()
                if airflow == 'F2B':
                    fan_direction = '1'
                elif airflow == 'B2F':
                    fan_direction = '0'
                else:
                    fan_direction = '2'

                psus[name.lower()] = {
                    'present': '1' if present else '0',
                    'status': format(status, 'x'),
                    'model_name': info.get('PN') if info.get('PN') not in
                                  (None, '', 'N/A', 'Builtin') else PSU_MODEL,
                    'serial_number': info.get('SN', 'N/A'),
                    'hardware_version': info.get('HWRev') if info.get('HWRev') not in
                                        (None, '', 'N/A') else PSU_HW_REV,
                    'vendor': info.get('Vendor', 'N/A'),
                    'type': info.get('InputType', inputs.get('Type', 'N/A')),
                    'led_status': '1' if status == 0 else '3',
                    'fan_direction': fan_direction,
                    'fan_speed': 0,
                    'fan_ratio': 0,
                    'fan_speed_max': 0,
                    'out_vol': self._psu_output_value(outputs, 'Voltage', 'Value', voltage_factors),
                    'out_cur': self._psu_output_value(outputs, 'Current', 'Value', current_factors),
                    'out_power': self._psu_output_value(outputs, 'Power', 'Value', power_factors),
                    'out_max_power': self._psu_output_value(outputs, 'Power', 'HighAlarm', power_factors),
                    'in_vol': PSU_ERR_VALUE,
                    'in_cur': PSU_ERR_VALUE,
                    'in_power': PSU_ERR_VALUE,
                }
            self.psus = psus or None
        except Exception:
            self.psus = None

    def update_fans(self, val):
        try:
            if not isinstance(val, dict):
                self.fans = None
                return
            legacy_fans = val.get('fan', None)
            if legacy_fans is not None:
                self.fans = legacy_fans
                return

            fans = {}
            for name, info in val.items():
                if not isinstance(name, str) or not name.lower().startswith('fan') or not isinstance(info, dict):
                    continue
                rotor = info.get('Rotor1', {})
                if not isinstance(rotor, dict):
                    rotor = {}

                present = str(info.get('Present', 'yes')).strip().lower()
                running = str(rotor.get('Running', 'yes')).strip().lower()
                alarm = str(rotor.get('HwAlarm', 'no')).strip().lower()
                if present in ('no', 'false', '0'):
                    status = '0'
                elif running in ('no', 'false', '0') or alarm in ('yes', 'true', '1'):
                    status = '2'
                else:
                    status = '1'

                speed = rotor.get('Speed', 0)
                speed_max = rotor.get('SpeedMax', None)
                pwm = 0
                if speed_max:
                    try:
                        pwm = int(round(float(speed) * 100 / float(speed_max)))
                    except (TypeError, ValueError, ZeroDivisionError):
                        pwm = 0
                pwm = max(0, min(100, pwm))

                airflow = str(info.get('AirFlow', '')).strip().upper()
                if airflow == 'F2B':
                    direction = '1'
                elif airflow == 'B2F':
                    direction = '0'
                else:
                    direction = '2'

                fans[name.lower()] = {
                    'status': status,
                    'model_name': info.get('PN', 'N/A'),
                    'serial_number': info.get('SN', 'N/A'),
                    'part_number': info.get('PN', 'N/A'),
                    'vendor': info.get('Vendor', 'N/A'),
                    'motor1': {'speed': speed, 'speed_max': speed_max},
                    'pwm': pwm,
                    'direction': direction,
                    'AirFlow': info.get('AirFlow', 'N/A'),
                    'led_status': '1' if status == '1' else ('2' if status == '2' else '0'),
                }
            self.fans = fans or None
        except Exception as e:
            self.fans = None

    def update_sensors(self, val):
        try:
            cur_sensors = val.get('cur_sensor', None)
            vol_sensors = val.get('vol_sensor', None)
            temp_sensors = val.get('temp_sensor', None)
            self.dcdc_sensors = {}
            self.temp_sensors = {}
            if cur_sensors is not None:
                for name, data in cur_sensors.items():
                    if isinstance(data, dict):
                        self.dcdc_sensors[name] = data
            if vol_sensors is not None:
                for name, data in vol_sensors.items():
                    if isinstance(data, dict):
                        self.dcdc_sensors[name] = data
            if temp_sensors is not None:
                for name, data in temp_sensors.items():
                    if isinstance(data, dict):
                        if name in self.temp_filter:
                            self.temp_sensors[name] = data
                            self.temp_sensors[name]["alias"] = self.temp_filter[name]
        except Exception as e:
            self.dcdc_sensors = None
            self.temp_sensors = None

    def update_temp_sensors(self, val):
        try:
            if not isinstance(val, dict):
                self.temp_sensors = None
                return
            legacy_sensors = val.get('temp_sensor', None)
            self.temp_sensors = {}
            if legacy_sensors is not None:
                for name, data in legacy_sensors.items():
                    if isinstance(data, dict) and name in self.temp_filter:
                        normalized = dict(data)
                        normalized["alias"] = self.temp_filter[name]
                        self.temp_sensors[name] = normalized
                return

            for name, data in val.items():
                if not isinstance(data, dict):
                    continue
                temp_id = self.temp_name_map.get(name)
                if temp_id is None:
                    continue
                unit = str(data.get('Unit', 'C')).upper()
                if unit != 'C':
                    continue
                normalized = dict(data)
                normalized['value'] = self._to_milli_celsius(self._temp_value(data, 'Value', 'value'))
                normalized['max'] = self._to_milli_celsius(self._temp_value(data, 'Max', 'max'))
                normalized['min'] = self._to_milli_celsius(self._temp_value(data, 'Min', 'min'))
                normalized['type'] = unit
                normalized['alias'] = self.temp_filter[temp_id]
                self.temp_sensors[temp_id] = normalized
        except Exception as e:
            self.temp_sensors = None

    def update_vol_sensors(self, val):
        try:
            if not isinstance(val, dict):
                self.vol_sensors = None
                return
            legacy_sensors = val.get('vol_sensor', None)
            if legacy_sensors is not None:
                self.vol_sensors = legacy_sensors
                return

            sensors = {}
            for name, data in val.items():
                if not isinstance(name, str) or not isinstance(data, dict):
                    continue
                unit = str(data.get('Unit', '')).upper()
                if not name.upper().endswith('_V') or unit not in ('V', 'MV'):
                    continue
                value = self._sensor_value(data, 'Value', 'value')
                high = self._sensor_value(data, 'Max', 'High', 'high')
                low = self._sensor_value(data, 'Min', 'Low', 'low')
                sensors[name] = {
                    'Name': name,
                    'Unit': unit,
                    'Value': value,
                    'High': high,
                    'Low': low,
                    'Max': high,
                    'Min': low,
                }
            self.vol_sensors = sensors or None
        except Exception as e:
            self.vol_sensors = None

    def update_cur_sensors(self, val):
        try:
            if not isinstance(val, dict):
                self.cur_sensors = None
                return
            legacy_sensors = val.get('cur_sensor', None)
            if legacy_sensors is not None:
                self.cur_sensors = legacy_sensors
                return

            sensors = {}
            for name, data in val.items():
                if not isinstance(name, str) or not isinstance(data, dict):
                    continue
                unit = str(data.get('Unit', '')).upper()
                if not name.upper().endswith('_C') or unit not in ('A', 'MA'):
                    continue
                value = self._sensor_value(data, 'Value', 'value')
                high = self._sensor_value(data, 'Max', 'High', 'high')
                low = self._sensor_value(data, 'Min', 'Low', 'low')
                sensors[name] = {
                    'Name': name,
                    'Unit': unit,
                    'Value': value,
                    'High': high,
                    'Low': low,
                    'Max': high,
                    'Min': low,
                }
            self.cur_sensors = sensors or None
        except Exception as e:
            self.cur_sensors = None

    # Interface for Psu
    def get_psu_total_number(self):
        psu_num = self.psu_config.get("number", 0)
        return psu_num


    @RestfulInfoUpdate()
    def get_psu_info(self, psu_name):
        if self.psus is None:
            return None
        return self.psus.get(psu_name)

    # Interface for Fan
    def get_fan_total_number(self):
        fan_num = self.fan_config.get("num_fantrays", 0)
        return fan_num

    def get_fan_rotor_number(self, fan_name):
        rotor_number = self.fan_config.get("num_fans_pertray", 0)
        return rotor_number

    @RestfulInfoUpdate()
    def get_fan_info(self, fan_name):
        if self.fans is None:
            return None
        return self.fans.get(fan_name)

    @RestfulInfoUpdate()
    def get_all_dcdc_sensors(self):
        return self.dcdc_sensors

    # Interface for dcdc
    @RestfulInfoUpdate()
    def get_dcdc_sensor_by_id(self, dcdc_id):
        if not self.dcdc_sensors:
            return None
        return self.dcdc_sensors.get(dcdc_id, None)

    def get_thermal_total_number(self):
        thermal_num = self.thermal_config.get("number", 0)
        return thermal_num

    @RestfulInfoUpdate()
    def get_all_temp_sensors(self):
        return self.temp_sensors

    @RestfulInfoUpdate()
    def get_temp_sensor_by_id(self, temp_id):
        if not self.temp_sensors:
            return None
        return self.temp_sensors.get(temp_id, None)

    @RestfulInfoUpdate()
    def get_all_vol_sensors(self):
        return self.vol_sensors

    @RestfulInfoUpdate()
    def get_vol_sensor_by_id(self, vol_id):
        if not self.vol_sensors:
            return None
        return self.vol_sensors.get(vol_id, None)

    @RestfulInfoUpdate()
    def get_all_cur_sensors(self):
        return self.cur_sensors

    @RestfulInfoUpdate()
    def get_cur_sensor_by_id(self, cur_id):
        if not self.cur_sensors:
            return None
        return self.cur_sensors.get(cur_id, None)

    def get_cpld_total_number(self):
        cpld_num = self.cpld_config.get("number", 0)
        return cpld_num

    def get_fw_by_id(self, fw_name):
        if "cpld" in fw_name:
            return self.get_cpld_by_id(fw_name)
        elif "bmc" in fw_name:
            return self.get_bmc_by_id(fw_name)
        elif "switch" in fw_name:
            return self.get_switch_by_id(fw_name)
        elif "bios" in fw_name:
            return self.get_bios_by_id(fw_name)
        elif "fpga" in fw_name:
            return self.get_fpga_by_id(fw_name)

    @RestfulInfoUpdate()
    def get_cpld_by_id(self, fw_type):
        if self.cplds is not None:
            cpld = self.cplds.get(fw_type, None)
            return cpld
        return None

    @RestfulInfoUpdate()
    def get_sysled(self):
        return self.sysled

    def _get_value(self, config):
        if config["gettype"] == "cmd":
            ret, output = exec_os_cmd(config["cmd"])
            return output

    def get_fpga_total_number(self):
        fpga_num = self.fpga_config.get("number", 0)
        return fpga_num

    def get_fpga_reg(self, config):
        if config is None:
            return "N/A"
        ret, tmp = dev_file_read(config["dev_path"], config["offset"], config["len"])
        if ret != True:
            return "N/A"
        reg = ""
        for index in range(len(tmp) - 1, -1, -1):
            val = hex(tmp[index]).replace("0x", "")
            reg = reg + val
        return reg

    @staticmethod
    def _pci_read(pcibus, slot, fn, bar, offset):
        if offset % 4 != 0:
            return None
        filename = "/sys/bus/pci/devices/0000:%02x:%02x.%x/resource%d" % (
            int(pcibus), int(slot), int(fn), int(bar))
        with open(filename, "r+b") as fd:
            size = os.path.getsize(filename)
            data = mmap.mmap(fd.fileno(), size, access=mmap.ACCESS_READ)
            result = data[offset:offset + 4]
            data.close()
        val = 0
        for item in result[::-1]:
            val = (val << 8) | item
        return val

    def _get_fpga_version(self):
        try:
            version = self._pci_read(FPGA_PCI_BUS, FPGA_PCI_SLOT, FPGA_PCI_FN,
                                     FPGA_PCI_BAR, 0x00)
            datetime = self._pci_read(FPGA_PCI_BUS, FPGA_PCI_SLOT, FPGA_PCI_FN,
                                      FPGA_PCI_BAR, 0x04)
            if version is None or datetime is None:
                return "N/A"
            return "%08x-%08x" % (version, datetime)
        except Exception as e:
            return "N/A"

    def get_fpga_by_id(self, fw_type):
        fw_dict = {}
        fpgas = self.fpga_config.get("fpgas", [])
        for i in fpgas:
            if fw_type == i["name"]:
                fw_dict['alias'] = i.get('alias', None)
                fpga_version = self._get_fpga_version()
                fw_dict['board_version'] = fpga_version
                fw_dict['firmware_version'] = fpga_version
                fw_dict['type'] = i.get('type', None)
                break
        return fw_dict

    def get_bios_by_id(self, fw_type):
        fw_dict = {}
        bios = self.bios_config.get("bios", [])
        for i in bios:
            if fw_type == i["name"]:
                fw_dict['alias'] = i.get('alias', None)
                fw_dict['board_version'] = self._get_value(i.get("board_version", None))
                fw_dict['firmware_version'] = self._get_value(i.get("firmware_version", None))
                fw_dict['type'] = self._get_value(i.get("type", None))
                break
        return fw_dict

    def get_switch_by_id(self, fw_type):
        fw_dict = {}
        sw = self.sw_config.get("switchs", [])
        for i in sw:
            if fw_type == i["name"]:
                for cmd in i.get("init_cmd", []):
                    exec_os_cmd(cmd)
                fw_dict['alias'] = i.get('alias', None)
                fw_dict['board_version'] = self._get_value(i.get("board_version", None)).split(" ")[0]
                fw_dict['firmware_version'] = self._get_value(i.get("firmware_version", None)).split(" ")[0]
                fw_dict['type'] = i.get('type', None)
                for cmd in i.get("deinit_cmd", []):
                    exec_os_cmd(cmd)
                break
        return fw_dict

    @RestfulInfoUpdate()
    def get_bmc_by_id(self, fw_type):
        fw_dict = {}
        if self.bmc is not None:
            bmc = self.bmc.get(fw_type)
            fw_dict['board_version'] = bmc.get('board_version', None)
            fw_dict['alias'] = bmc.get('alias', None)
            fw_dict['firmware_version'] = bmc.get('firmware_version', None)
            fw_dict['type'] = bmc.get('type', None)
        return fw_dict

    def get_bmc_total_number(self):
        bmc_num = self.bmc_config.get("number", 0)
        return bmc_num

    def get_bios_total_number(self):
        num = self.bios_config.get("number", 0)
        return num

    def get_sw_total_number(self):
        num = self.sw_config.get("number", 0)
        return num

    def get_onie_e2_path(self, e2_name):
        if self.eeprom_config is None:
            return "/sys/bus/i2c/devices/1-0056/eeprom"
        return self.eeprom_config.get("e2loc").get("loc")

    def get_cpu_reboot_cause(self):
        if self.reboot_cause_config is None:
            return 0
        check_point = self.reboot_cause_config.get('check_point', None)
        if check_point is not None:
            ret, val = get_value(check_point)
            if ret == True:
                return val
        return 0
