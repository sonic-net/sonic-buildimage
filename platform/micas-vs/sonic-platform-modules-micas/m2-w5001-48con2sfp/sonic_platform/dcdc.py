#!/usr/bin/env python3
#
# Voltage and current sensor implementations backed by the BMC REST API.
#

import time

from sonic_platform_base.sensor_base import SensorBase


class Sensor(SensorBase):
    TYPE = "SENSOR_TYPE"

    def __init__(self, interface_obj, sensor_id, index, getter_name, default_unit):
        self.restful = interface_obj
        self.sensor_id = sensor_id
        self.index = index
        self.getter = getattr(interface_obj, getter_name)
        self.default_unit = default_unit
        self.sensor_dict = {}
        self.update_time = 0
        self.minimum = None
        self.maximum = None

    @classmethod
    def get_type(cls):
        return cls.TYPE

    def sensor_dict_update(self):
        local_time = time.time()
        if not self.sensor_dict or (local_time - self.update_time) >= 1:
            self.update_time = local_time
            self.sensor_dict = self.getter(self.sensor_id) or {}

    def _get(self, key):
        self.sensor_dict_update()
        return self.sensor_dict.get(key)

    def _number(self, value):
        if value is None or value == "N/A" or value == "NA":
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _first_number(self, *values):
        for value in values:
            number = self._number(value)
            if number is not None:
                return number
        return None

    def get_presence(self):
        return True

    def get_model(self):
        return "N/A"

    def get_serial(self):
        return "N/A"

    def get_revision(self):
        return "N/A"

    def get_name(self):
        self.sensor_dict_update()
        return self.sensor_dict.get("Name", self.sensor_id)

    def get_unit(self):
        unit = self._get("Unit")
        return unit if unit else self.default_unit

    def get_value(self):
        value = self._number(self._get("Value"))
        if value is None:
            return "N/A"
        value = round(value, 3)
        if self.minimum is None or value < self.minimum:
            self.minimum = value
        if self.maximum is None or value > self.maximum:
            self.maximum = value
        return value

    def get_high_threshold(self):
        value = self._first_number(self._get("High"), self._get("Max"))
        return "N/A" if value is None else round(value, 3)

    def get_low_threshold(self):
        value = self._first_number(self._get("Low"), self._get("Min"))
        return "N/A" if value is None else round(value, 3)

    def get_high_critical_threshold(self):
        value = self._number(self._get("Max"))
        return "N/A" if value is None else round(value, 3)

    def get_low_critical_threshold(self):
        value = self._number(self._get("Min"))
        return "N/A" if value is None else round(value, 3)

    def get_status(self):
        value = self._number(self._get("Value"))
        if value is None:
            return False
        high = self._first_number(self._get("High"), self._get("Max"))
        low = self._first_number(self._get("Low"), self._get("Min"))
        if high is not None and value > high:
            return False
        if low is not None and value < low:
            return False
        return True

    def set_high_threshold(self, value):
        return False

    def set_low_threshold(self, value):
        return False

    def set_high_critical_threshold(self, value):
        return False

    def set_low_critical_threshold(self, value):
        return False

    def get_minimum_recorded(self):
        if self.minimum is None:
            self.get_value()
        return "N/A" if self.minimum is None else self.minimum

    def get_maximum_recorded(self):
        if self.maximum is None:
            self.get_value()
        return "N/A" if self.maximum is None else self.maximum

    def get_position_in_parent(self):
        return self.index

    def is_replaceable(self):
        return False


class VoltageSensor(Sensor):
    TYPE = "SENSOR_TYPE_VOLTAGE"

    def __init__(self, interface_obj, sensor_id, index):
        super(VoltageSensor, self).__init__(interface_obj, sensor_id, index,
                                            "get_vol_sensor_by_id", "V")


class CurrentSensor(Sensor):
    TYPE = "SENSOR_TYPE_CURRENT"

    def __init__(self, interface_obj, sensor_id, index):
        super(CurrentSensor, self).__init__(interface_obj, sensor_id, index,
                                            "get_cur_sensor_by_id", "A")
