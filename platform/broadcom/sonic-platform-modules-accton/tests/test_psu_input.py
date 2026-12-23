"""Opt-in input telemetry on FSF019-equipped AS7326 and AS7726 platforms."""

import json
import unittest

from platform_test_utils import DEVICE, SOURCE, definitions, platform_directory
from test_psu_sensors import sensors


class PsuInput(unittest.TestCase):
    def test_platforms_opt_in_and_native_as5835_stays_unsupported(self):
        for model in ("as7326_56x", "as7726_32x"):
            cls = definitions(platform_directory(model) + "psu.py",
                              PddfPsu=object,
                              PsuInputTelemetry=sensors.PsuInputTelemetry)["Psu"]
            self.assertTrue(issubclass(cls, sensors.PsuInputTelemetry))
        cls = definitions(platform_directory("as5835_54x") + "psu.py",
                          PddfPsu=object)["Psu"]
        for method in ("get_input_voltage", "get_input_current", "get_input_power"):
            with self.assertRaises(NotImplementedError):
                getattr(object.__new__(cls), method)()

    def test_both_platforms_register_verified_addresses_and_commands(self):
        for model, expected in (
                ("as7326_56x", {"PSU1-PMBUS": (17, 0x59), "PSU2-PMBUS": (13, 0x5b)}),
                ("as7726_32x", {"PSU1-PMBUS": (50, 0x5b), "PSU2-PMBUS": (49, 0x58)})):
            data = json.loads((SOURCE / (DEVICE + model + "-r0/pddf/pddf-device.json")).read_text())
            for device, (bus, address) in expected.items():
                interface = data[device]["i2c"]
                self.assertEqual(int(interface["topo_info"]["parent_bus"], 0), bus)
                self.assertEqual(int(interface["topo_info"]["dev_addr"], 0), address)
                attrs = interface["attr_list"]
                for name, register in (("psu_v_in", 0x88), ("psu_i_in", 0x89), ("psu_p_in", 0x97)):
                    matches = [a for a in attrs if a["attr_name"] == name]
                    self.assertEqual(len(matches), 1)
                    attr = matches[0]
                    self.assertEqual(int(attr["attr_devaddr"], 0), address)
                    self.assertEqual(int(attr["attr_offset"], 0), register)
                    self.assertEqual(attr["attr_devtype"], "pmbus")
                    self.assertEqual(int(attr["attr_len"]), 2)
        native = (SOURCE / (DEVICE + "as5835_54x-r0/sonic_platform/chassis.py")).read_text()
        self.assertNotIn("PsuInput", native)
