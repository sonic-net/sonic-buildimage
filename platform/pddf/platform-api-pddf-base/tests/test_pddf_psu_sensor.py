"""Exercise the shared PSU sensor API using simulated PSU readings."""

import unittest
from unittest.mock import Mock

from sonic_platform_base.sensor_base import CurrentSensorBase, VoltageSensorBase
from sonic_platform_pddf_base import pddf_psu_sensor as sensors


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
    def setUp(self):
        self.psu = Psu()
        self.voltage = sensors.PsuVoltageSensor(self.psu, 1)
        self.current = sensors.PsuCurrentSensor(self.psu, 1)

    def test_real_sensor_api_units_names_and_hardware_voltage_limits(self):
        self.assertIsInstance(self.voltage, VoltageSensorBase)
        self.assertIsInstance(self.current, CurrentSensorBase)
        self.assertEqual(self.voltage.get_unit(), "mV")
        self.assertEqual(self.current.get_unit(), "mA")
        self.assertAlmostEqual(self.voltage.get_value(), 12062)
        self.assertEqual(self.current.get_value(), 5000)
        self.assertEqual(self.voltage.get_name(), "PSU1_Output_Voltage")
        self.assertEqual(self.current.get_name(), "PSU1_Output_Current")
        self.assertEqual(self.voltage.get_position_in_parent(), 1)
        self.assertTrue(self.voltage.is_replaceable())
        self.assertAlmostEqual(self.voltage.get_low_threshold(), 11390)
        self.assertAlmostEqual(self.voltage.get_high_threshold(), 12593)

    def test_unsupported_current_and_critical_limits_are_unavailable(self):
        self.assertIsNone(self.current.get_low_threshold())
        self.assertIsNone(self.current.get_high_threshold())
        for sensor in (self.voltage, self.current):
            self.assertIsNone(sensor.get_low_critical_threshold())
            self.assertIsNone(sensor.get_high_critical_threshold())

    def test_absence_and_failed_power_do_not_report_false_zero_readings(self):
        for field in ("present", "good"):
            with self.subTest(field=field):
                setattr(self.psu, field, False)
                self.assertIsNone(self.voltage.get_value())
                self.assertIsNone(self.current.get_value())
                self.assertIsNone(self.voltage.get_low_threshold())
                self.assertIsNone(self.voltage.get_high_threshold())
                setattr(self.psu, field, True)
                self.assertAlmostEqual(self.voltage.get_value(), 12062)

    def test_invalid_samples_are_unavailable_and_zero_is_valid_when_power_good(self):
        for value in (None, True, False, float('nan'), float('inf'), -1, "bad"):
            with self.subTest(value=value):
                self.psu.voltage = self.psu.current = value
                self.assertIsNone(self.voltage.get_value())
                self.assertIsNone(self.current.get_value())
        self.psu.voltage = self.psu.current = 0
        self.assertEqual(self.voltage.get_value(), 0)
        self.assertEqual(self.current.get_value(), 0)

    def test_transient_read_failures_recover(self):
        for error in (OSError, ValueError, TypeError, NotImplementedError):
            self.psu.get_voltage = Mock(side_effect=error)
            self.assertIsNone(self.voltage.get_value())
        self.psu.get_voltage = Mock(return_value=12.0)
        self.assertEqual(self.voltage.get_value(), 12000)

    def test_missing_or_zero_voltage_limits_stay_unavailable(self):
        for value in (0, None, float('nan'), -1):
            self.psu.get_voltage_low_threshold = Mock(return_value=value)
            self.assertIsNone(self.voltage.get_low_threshold())
        self.psu.get_voltage_high_threshold = Mock(side_effect=NotImplementedError)
        self.assertIsNone(self.voltage.get_high_threshold())

    def test_extrema_track_samples_and_reset_on_removal_or_read_failure(self):
        self.voltage.get_value()
        self.psu.voltage = 12.2
        self.voltage.get_value()
        self.assertAlmostEqual(self.voltage.get_minimum_recorded(), 12062)
        self.assertAlmostEqual(self.voltage.get_maximum_recorded(), 12200)
        for unavailable in ("absent", "invalid"):
            if unavailable == "absent": self.psu.present = False
            else: self.psu.voltage = None
            self.assertIsNone(self.voltage.get_minimum_recorded())
            self.assertIsNone(self.voltage.get_maximum_recorded())
            self.psu.present = True
            self.psu.voltage = 12.1
            self.assertEqual(self.voltage.get_minimum_recorded(), 12100)
            self.assertEqual(self.voltage.get_maximum_recorded(), 12100)



class InputPsu(sensors.PsuInputTelemetry):
    def __init__(self):
        self.psu_index = 2
        self.get_name = Mock(return_value="PSU2")
        self.get_presence = Mock(return_value=True)
        self.get_status = Mock(return_value=True)
        self.pddf_obj = Mock()


class PsuInput(unittest.TestCase):
    def setUp(self):
        self.psu = InputPsu()
        self.values = {"psu_v_in": "227500", "psu_i_in": "312.5", "psu_p_in": "76000000"}

        def read(device, attribute):
            return {"status": self.values[attribute]} if attribute in self.values else None

        self.psu.pddf_obj.get_attr_name_output.side_effect = read

    def test_api_units_and_selected_psu(self):
        self.assertEqual(self.psu.get_input_voltage(), 227.5)
        self.assertEqual(self.psu.get_input_current(), 0.3125)
        self.assertEqual(self.psu.get_input_power(), 76)
        self.psu.pddf_obj.get_attr_name_output.assert_called_with("PSU2", "psu_p_in")

    def test_absent_or_faulted_psu_does_not_read_bus(self):
        for getter in (self.psu.get_presence, self.psu.get_status):
            getter.return_value = False
            for method in (self.psu.get_input_voltage, self.psu.get_input_current, self.psu.get_input_power):
                self.assertIsNone(method())
            getter.return_value = True
        self.psu.pddf_obj.get_attr_name_output.assert_not_called()

    def test_missing_invalid_and_error_readings_recover(self):
        for attr, method in (("psu_v_in", self.psu.get_input_voltage),
                             ("psu_i_in", self.psu.get_input_current),
                             ("psu_p_in", self.psu.get_input_power)):
            for value in (None, "", "bad", "nan", "inf", "-1", True, False):
                self.values[attr] = value
                self.assertIsNone(method())
            del self.values[attr]
            self.assertIsNone(method())
            self.values[attr] = "0"
            self.assertEqual(method(), 0)
        reader = self.psu.pddf_obj.get_attr_name_output
        reader.side_effect = OSError
        self.assertIsNone(self.psu.get_input_power())
        reader.side_effect = None
        reader.return_value = {"status": "80000000"}
        self.assertEqual(self.psu.get_input_power(), 80)

    def test_input_sensors_units_limits_and_recovery(self):
        for cls, name, expected, unit, attr in (
                (sensors.PsuInputVoltageSensor, "Voltage", 227500, "mV", "psu_v_in"),
                (sensors.PsuInputCurrentSensor, "Current", 312.5, "mA", "psu_i_in")):
            sensor = cls(self.psu, 2)
            self.assertEqual(sensor.get_name(), "PSU2_Input_" + name)
            self.assertEqual(sensor.get_position_in_parent(), 2)
            self.assertEqual(sensor.get_unit(), unit)
            self.assertEqual(sensor.get_value(), expected)
            for method in (sensor.get_low_threshold, sensor.get_high_threshold,
                           sensor.get_low_critical_threshold, sensor.get_high_critical_threshold):
                self.assertIsNone(method())
            self.values[attr] = None
            self.assertIsNone(sensor.get_value())
            self.assertIsNone(sensor.get_minimum_recorded())
            self.assertIsNone(sensor.get_maximum_recorded())
            self.values[attr] = str(expected + 1)
            self.assertEqual(sensor.get_minimum_recorded(), expected + 1)
            self.assertEqual(sensor.get_maximum_recorded(), expected + 1)
