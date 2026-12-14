#!/usr/bin/env python3

import requests


class SensorUtil:
    BMC_BASE = "http://240.1.1.1:8080/api"

    def __init__(self):
        self.sensor_info_uri = self.BMC_BASE + "/sensor/info"

    def _get_sensor_info(self, tmout=30):
        try:
            response = requests.get(self.sensor_info_uri, timeout=tmout)
            response.raise_for_status()
            data = response.json()
        except (requests.RequestException, ValueError):
            return None
        return data.get("data") if data else None

    def get_all(self):
        sensor_data = self._get_sensor_info()
        if not sensor_data:
            return {}

        sensor_info = {}
        units = {"C": "temperature", "A": "amp", "V": "voltage", "RPM": "RPM", "W": "power"}
        for name, value in sensor_data.items():
            if name == "Number" or not isinstance(value, dict):
                continue
            sensor_type = units.get(value.get("Unit"))
            if sensor_type is None:
                continue
            group = name.split("_")[0]
            info = {
                "LowThd": value.get("Min"),
                "HighThd": value.get("Max"),
                "Value": value.get("Value"),
                "Type": sensor_type,
            }
            sensor_info.setdefault(group, {})[name] = info
        return sensor_info

    def get_num_sensors(self):
        return sum(
            len(group)
            for name, group in self.get_all().items()
            if name != "Number"
        )
