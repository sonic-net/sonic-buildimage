"""PSU-backed chassis voltage/current sensors and platform opt-in."""

import importlib.util
import json
import sys
import unittest
from unittest.mock import Mock

from platform_test_utils import BASE, DEVICE, SOURCE, definitions, platform_directory

sys.path.insert(0, str(SOURCE / "src/sonic-platform-common"))

spec = importlib.util.spec_from_file_location(
    "psu_sensor_test", SOURCE / "platform/pddf/platform-api-pddf-base/"
    "sonic_platform_pddf_base/pddf_psu_sensor.py")
sensors = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sensors)


class Psu:
    def __init__(self):
        self.present = True
        self.good = True
        self.voltage = 12.062
        self.current = 5.0

    def get_name(self): return "PSU1"
    def get_presence(self): return self.present
    def get_status(self): return self.good
    def get_voltage(self): return self.voltage
    def get_current(self): return self.current
    def get_voltage_low_threshold(self): return 11.39
    def get_voltage_high_threshold(self): return 12.593


class PsuSensors(unittest.TestCase):
    def test_chassis_preserve_existing_inventory_and_wrap_each_psu(self):
        for model in ("as7326_56x", "as7726_32x"):
            with self.subTest(model=model):
                psus = [Psu(), Psu()]
                existing = object()
                class PddfChassis:
                    def __init__(self, data, plugin):
                        self._psu_list = psus
                        self._thermal_list = [existing]
                        self._voltage_sensor_list = [existing]
                        self._current_sensor_list = [existing]
                cls = definitions(platform_directory(model) + "chassis.py",
                                  PddfChassis=PddfChassis,
                                  CpuThermal=Mock(discover=Mock(return_value=[])),
                                  PsuVoltageSensor=sensors.PsuVoltageSensor,
                                  PsuCurrentSensor=sensors.PsuCurrentSensor,
                                  PsuInputVoltageSensor=sensors.PsuInputVoltageSensor,
                                  PsuInputCurrentSensor=sensors.PsuInputCurrentSensor)["Chassis"]
                chassis = cls(None, None)
                self.assertEqual(chassis._thermal_list, [existing])
                for inventory in (chassis._voltage_sensor_list, chassis._current_sensor_list):
                    self.assertIs(inventory[0], existing)
                    self.assertEqual(len(inventory), 5)
                    self.assertEqual([s.get_position_in_parent() for s in inventory[1:]], [1, 2, 1, 2])
                    for sensor, psu in zip(inventory[1:], psus + psus):
                        self.assertIs(sensor._psu, psu)
                config = json.loads((SOURCE / (DEVICE + model + "-r0/pmon_daemon_control.json")).read_text())
                self.assertIs(config["include_sensormond"], True)
