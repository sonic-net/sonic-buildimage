#!/usr/bin/env python

import dataclasses
import datetime
import os
import time

import pytest
import sys

from fixtures.test_helpers_adm1266 import create_raw_adm1266_blackbox_record
from fixtures.test_helpers_common import temp_file
from unittest.mock import Mock, patch, create_autospec


@pytest.fixture
def mock_dpm_logger():
    """Mock the DpmLogger class to avoid writing to filesystem."""
    dpm_logger = Mock()
    dpm_logger.DpmLogger = Mock()
    with patch.dict(sys.modules, {"sonic_platform.dpm_logger": dpm_logger}):
        yield dpm_logger


@pytest.fixture
def reboot_cause_manager_module(mock_dpm_logger):
    """Loads the module before each test. This is to let conftest.py run first."""
    from sonic_platform import reboot_cause_manager

    yield reboot_cause_manager


class TestRebootCauseManager:
    """Test class for RebootCauseManager functionality."""

    def test_summarize_reboot_causes_sw_reboot(self, reboot_cause_manager_module):
        # Given
        with temp_file(
            "User issued 'reboot' command [User: admin, Time: Thu Oct  2 11:22:56 PM UTC 2025]"
        ) as sw_reboot_cause_filepath:
            pddf_data = {}  # Empty pddf_data for tests without DPM devices
            pddf_plugin_data = {"REBOOT_CAUSE": {"reboot_cause_file": sw_reboot_cause_filepath}}

            # When
            reboot_cause_manager = reboot_cause_manager_module.RebootCauseManager(
                pddf_data, pddf_plugin_data
            )
            reboot_causes = reboot_cause_manager.summarize_reboot_causes()

            # Then
            assert len(reboot_causes) == 1
            assert reboot_causes[0] == reboot_cause_manager_module.RebootCause(
                type=reboot_cause_manager_module.RebootCause.Type.SOFTWARE,
                source="SW",
                timestamp=datetime.datetime(2025, 10, 2, 23, 22, 56, tzinfo=datetime.timezone.utc),
                cause="reboot",
                description="User issued 'reboot' command [User: admin, Time: Thu Oct  2 11:22:56 PM UTC 2025]",
                chassis_reboot_cause_category="REBOOT_CAUSE_NON_HARDWARE",
            )

    def test_summarize_reboot_causes_sw_kernel_panic(self, reboot_cause_manager_module):
        # Given
        with temp_file(
            "Kernel Panic - Out of memory [Time: Thu Oct  21 11:22:59 PM UTC 2025]"
        ) as sw_reboot_cause_filepath:
            pddf_data = {}  # Empty pddf_data for tests without DPM devices
            pddf_plugin_data = {"REBOOT_CAUSE": {"reboot_cause_file": sw_reboot_cause_filepath}}

            # When
            reboot_cause_manager = reboot_cause_manager_module.RebootCauseManager(
                pddf_data, pddf_plugin_data
            )
            reboot_causes = reboot_cause_manager.summarize_reboot_causes()

            # Then
            assert reboot_causes == [
                reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.SOFTWARE,
                    source="SW",
                    timestamp=datetime.datetime(
                        2025, 10, 21, 23, 22, 59, tzinfo=datetime.timezone.utc
                    ),
                    cause="Kernel Panic - Out of memory",
                    description="Kernel Panic - Out of memory [Time: Thu Oct  21 11:22:59 PM UTC 2025]",
                    chassis_reboot_cause_category="REBOOT_CAUSE_NON_HARDWARE",
                )
            ]

    def test_summarize_reboot_causes_sw_others(self, reboot_cause_manager_module):
        # Given
        FULL_SW_CAUSE = "Some software causes that don't match known patterns"
        with temp_file(FULL_SW_CAUSE) as sw_reboot_cause_filepath:
            pddf_data = {}  # Empty pddf_data for tests without DPM devices
            pddf_plugin_data = {"REBOOT_CAUSE": {"reboot_cause_file": sw_reboot_cause_filepath}}

            # When
            reboot_cause_manager = reboot_cause_manager_module.RebootCauseManager(
                pddf_data, pddf_plugin_data
            )
            reboot_causes = reboot_cause_manager.summarize_reboot_causes()

            # Then
            assert reboot_causes == [
                reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.SOFTWARE,
                    source="SW",
                    timestamp=reboot_cause_manager_module.UNKNOWN_TIMESTAMP,
                    cause=FULL_SW_CAUSE,
                    description=FULL_SW_CAUSE,
                    chassis_reboot_cause_category="REBOOT_CAUSE_NON_HARDWARE",
                )
            ]

    def test_summarize_reboot_causes_sw_unknown(self, reboot_cause_manager_module):
        # Given
        with temp_file("Unknown") as sw_reboot_cause_filepath:
            pddf_data = {}  # Empty pddf_data for tests without DPM devices
            pddf_plugin_data = {"REBOOT_CAUSE": {"reboot_cause_file": sw_reboot_cause_filepath}}

            # When
            reboot_cause_manager = reboot_cause_manager_module.RebootCauseManager(
                pddf_data, pddf_plugin_data
            )
            reboot_causes = reboot_cause_manager.summarize_reboot_causes()

            # Then
            assert reboot_causes == []

    def test_summarize_reboot_causes_hw_many_adm1266(
        self, mock_dpm_logger, reboot_cause_manager_module
    ):
        # Given
        # DPM1: [unknown         (p=10), fault_from_pdi1 (p=11)               ]; current_powerup_counter = 12
        # DPM2: [fault_from_pdi1 (p=1) , fault_from_pdi2 (p=2) , unknown (p=3)]; current_powerup_counter = 3
        DPM_1_RECORDS = [
            # 1st powerup - no fault.
            create_raw_adm1266_blackbox_record(uid=1, powerup_counter=10),  # No PDI
            # 2nd powerup - has fault.
            create_raw_adm1266_blackbox_record(uid=2, powerup_counter=11),  # No PDI
            create_raw_adm1266_blackbox_record(
                uid=3,
                powerup_counter=11,
                pdio_in=0b0000_0000_0000_0001,  # PDI1
                timestamp=datetime.datetime(2025, 10, 2, 23, 22, 56, tzinfo=datetime.timezone.utc),
            ),
        ]
        DPM_2_RECORDS = [
            # 1st powerup - has fault.
            create_raw_adm1266_blackbox_record(uid=1234, powerup_counter=1),  # No PDI
            create_raw_adm1266_blackbox_record(
                uid=1235,
                powerup_counter=1,
                pdio_in=0b0000_0000_0000_0001,  # PDI1
                timestamp=datetime.timedelta(seconds=70),
            ),
            # 2nd powerup - has fault.
            create_raw_adm1266_blackbox_record(
                uid=1236,
                powerup_counter=2,
                pdio_in=0b0000_0000_0001_0010,  # PDI5, PDI2
                timestamp=datetime.timedelta(seconds=140),
            ),
            # 3rd powerup - no fault.
            create_raw_adm1266_blackbox_record(uid=1237, powerup_counter=3),  # No PDI
            create_raw_adm1266_blackbox_record(uid=1238, powerup_counter=3),  # No PDI
        ]
        with (
            temp_file(content=b"".join(DPM_1_RECORDS)) as nvmem_path_1,
            temp_file(content=b"".join(DPM_2_RECORDS)) as nvmem_path_2,
            temp_file(content="") as rtc_epoch_offset_path_1,
            temp_file(content="") as rtc_epoch_offset_path_2,
            temp_file(content="12") as powerup_counter_path_1,
            temp_file(content="3") as powerup_counter_path_2,
        ):
            pddf_data = {
                "DPM1": {"i2c": {"topo_info": {"parent_bus": "0x0", "dev_addr": "0x40"}}},
                "DPM2": {"i2c": {"topo_info": {"parent_bus": "0x0", "dev_addr": "0x41"}}},
            }
            pddf_plugin_data = {
                "DPM": {
                    "test-dpm1": {
                        "type": "adm1266",
                        "dpm": "DPM1",
                        "dpm_signal_to_fault_cause": [
                            {
                                "pdio_mask": "0b0000_0000_0000_0001",  # PDI1
                                "gpio_mask": "0b0000_0000_0000_0000",
                                "pdio_value": "0b0000_0000_0000_0001",  # PDI1
                                "gpio_value": "0b0000_0000_0000_0000",
                                "hw_cause": "HW_CAUSE_OF_DPM1_PDI1",
                                "hw_desc": "HW_DESC_OF_DPM1_PDI1",
                                "reboot_cause": "REBOOT_CAUSE_OF_DPM1_PDI1",
                            }
                        ],
                    },
                    "test-dpm2": {
                        "type": "adm1266",
                        "dpm": "DPM2",
                        "dpm_signal_to_fault_cause": [
                            {
                                "pdio_mask": "0b0000_0000_0000_0001",  # PDI1
                                "gpio_mask": "0b0000_0000_0000_0000",
                                "pdio_value": "0b0000_0000_0000_0001",  # PDI1
                                "gpio_value": "0b0000_0000_0000_0000",
                                "hw_cause": "HW_CAUSE_OF_DPM2_PDI1",
                                "hw_desc": "HW_DESC_OF_DPM2_PDI1",
                                "reboot_cause": "REBOOT_CAUSE_OF_DPM2_PDI1",
                            },
                            {
                                "pdio_mask": "0b0000_0000_0000_0010",  # PDI2
                                "gpio_mask": "0b0000_0000_0000_0000",
                                "pdio_value": "0b0000_0000_0000_0010",  # PDI2
                                "gpio_value": "0b0000_0000_0000_0000",
                                "hw_cause": "HW_CAUSE_OF_DPM2_PDI2",
                                "hw_desc": "HW_DESC_OF_DPM2_PDI2",
                                "reboot_cause": "REBOOT_CAUSE_OF_DPM2_PDI2",
                            },
                        ],
                    },
                }
            }

            # When
            reboot_cause_manager = reboot_cause_manager_module.RebootCauseManager(
                pddf_data, pddf_plugin_data
            )
            # Override the calculated paths with our temp files for testing
            for dpm in reboot_cause_manager._dpm_devices:
                if dpm.get_name() == "test-dpm1":
                    dpm._nvmem_path = nvmem_path_1
                    dpm._powerup_counter_path = powerup_counter_path_1
                    dpm._rtc_epoch_offset_path = rtc_epoch_offset_path_1
                elif dpm.get_name() == "test-dpm2":
                    dpm._nvmem_path = nvmem_path_2
                    dpm._powerup_counter_path = powerup_counter_path_2
                    dpm._rtc_epoch_offset_path = rtc_epoch_offset_path_2
            reboot_causes = reboot_cause_manager.summarize_reboot_causes()

            # Then
            assert reboot_causes == [
                reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.HARDWARE,
                    source="test-dpm2",
                    timestamp=datetime.timedelta(seconds=70),
                    cause="HW_CAUSE_OF_DPM2_PDI1",
                    description="HW_DESC_OF_DPM2_PDI1",
                    chassis_reboot_cause_category="REBOOT_CAUSE_OF_DPM2_PDI1",
                ),
                reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.HARDWARE,
                    source="test-dpm1",
                    timestamp=datetime.datetime(
                        2025, 10, 2, 23, 22, 56, tzinfo=datetime.timezone.utc
                    ),
                    cause="HW_CAUSE_OF_DPM1_PDI1",
                    description="HW_DESC_OF_DPM1_PDI1",
                    chassis_reboot_cause_category="REBOOT_CAUSE_OF_DPM1_PDI1",
                ),
            ]
            # Verify that the DPM records are also saved to history.
            mock_dpm_logger.DpmLogger().save.assert_called_once()
            args, _ = mock_dpm_logger.DpmLogger().save.call_args
            causes, dpm_to_reboot_causes = args
            assert isinstance(causes, list), "First param to DpmLogger.save() should be a list"
            assert isinstance(
                dpm_to_reboot_causes, dict
            ), "Second param to DpmLogger.save() should be a dict"
            records = []
            for rc_entries in dpm_to_reboot_causes.values():
                for rc_entry in rc_entries:
                    records.extend(rc_entry.dpm_records)
            assert {
                "uid": "1",
                "dpm_name": "test-dpm1",
                "powerup_counter": "10",
                "pdio_in_[16:1]": "0b0000000000000000",
            }.items() <= records[0].as_dict().items()
            assert {
                "uid": "2",
                "dpm_name": "test-dpm1",
                "powerup_counter": "11",
                "pdio_in_[16:1]": "0b0000000000000000",
            }.items() <= records[1].as_dict().items()
            assert {
                "timestamp": "2025-10-02 23:22:56 UTC",
                "uid": "3",
                "dpm_name": "test-dpm1",
                "powerup_counter": "11",
                "pdio_in_[16:1]": "0b0000000000000001 [PDI1]",
            }.items() <= records[2].as_dict().items()
            assert {
                "uid": "1234",
                "dpm_name": "test-dpm2",
                "powerup_counter": "1",
                "pdio_in_[16:1]": "0b0000000000000000",
            }.items() <= records[3].as_dict().items()
            assert {
                "timestamp": "70.000000s after power-on",
                "uid": "1235",
                "dpm_name": "test-dpm2",
                "powerup_counter": "1",
                "pdio_in_[16:1]": "0b0000000000000001 [PDI1]",
            }.items() <= records[4].as_dict().items()
            assert {
                "timestamp": "140.000000s after power-on",
                "uid": "1236",
                "dpm_name": "test-dpm2",
                "powerup_counter": "2",
                "pdio_in_[16:1]": "0b0000000000010010 [PDI5, PDI2]",
            }.items() <= records[5].as_dict().items()
            assert {
                "uid": "1237",
                "dpm_name": "test-dpm2",
                "powerup_counter": "3",
                "pdio_in_[16:1]": "0b0000000000000000",
            }.items() <= records[6].as_dict().items()
            assert {
                "uid": "1238",
                "dpm_name": "test-dpm2",
                "powerup_counter": "3",
                "pdio_in_[16:1]": "0b0000000000000000",
            }.items() <= records[7].as_dict().items()

    def test_summarize_reboot_causes_hw_unknown(self, reboot_cause_manager_module):
        # Given
        DPM_RECORDS = [
            create_raw_adm1266_blackbox_record(uid=1, powerup_counter=10),  # No PDI
            create_raw_adm1266_blackbox_record(uid=2, powerup_counter=11),  # No PDI
        ]
        with (
            temp_file(content=b"".join(DPM_RECORDS)) as nvmem_path,
            temp_file(content="12") as powerup_counter_path,
        ):
            pddf_plugin_data = {
                "DPM": {
                    "test-dpm": {
                        "type": "adm1266",
                        "dpm": "DPM",
                        "dpm_signal_to_fault_cause": [],
                    }
                }
            }

            # When
            pddf_data = {"DPM": {"i2c": {"topo_info": {"parent_bus": "0x0", "dev_addr": "0x40"}}}}
            reboot_cause_manager = reboot_cause_manager_module.RebootCauseManager(pddf_data, pddf_plugin_data)
            # Override the calculated paths with our temp files for testing
            for dpm in reboot_cause_manager._dpm_devices:
                if dpm.get_name() == "test-dpm":
                    dpm._nvmem_path = nvmem_path
                    dpm._powerup_counter_path = powerup_counter_path
            reboot_causes = reboot_cause_manager.summarize_reboot_causes()

            # Then
            assert reboot_causes == [
                reboot_cause_manager_module.UNKNOWN_HW_REBOOT_CAUSE,
                reboot_cause_manager_module.UNKNOWN_HW_REBOOT_CAUSE,
            ]

    def test_summarize_reboot_causes_hw_two_dpms_no_reboot(self, reboot_cause_manager_module):
        # Given
        DPM_1_RECORDS = []  # empty
        DPM_2_RECORDS = [
            create_raw_adm1266_blackbox_record(uid=1, powerup_counter=10)  # No PDI/faults
        ]
        with (
            temp_file(content=b"".join(DPM_1_RECORDS)) as nvmem_path_1,
            temp_file(content=b"".join(DPM_2_RECORDS)) as nvmem_path_2,
            temp_file(content="1") as powerup_counter_path_1,
            temp_file(content="10") as powerup_counter_path_2,
        ):
            pddf_plugin_data = {
                "DPM": {
                    "test-dpm1": {
                        "type": "adm1266",
                        "dpm": "DPM1",
                        "dpm_signal_to_fault_cause": [],
                    },
                    "test-dpm2": {
                        "type": "adm1266",
                        "dpm": "DPM2",
                        "dpm_signal_to_fault_cause": [],
                    },
                }
            }

            # When
            pddf_data = {
                "DPM1": {"i2c": {"topo_info": {"parent_bus": "0x0", "dev_addr": "0x40"}}},
                "DPM2": {"i2c": {"topo_info": {"parent_bus": "0x0", "dev_addr": "0x41"}}},
            }
            reboot_cause_manager = reboot_cause_manager_module.RebootCauseManager(pddf_data, pddf_plugin_data)
            # Override the calculated paths with our temp files for testing
            for dpm in reboot_cause_manager._dpm_devices:
                if dpm.get_name() == "test-dpm1":
                    dpm._nvmem_path = nvmem_path_1
                    dpm._powerup_counter_path = powerup_counter_path_1
                elif dpm.get_name() == "test-dpm2":
                    dpm._nvmem_path = nvmem_path_2
                    dpm._powerup_counter_path = powerup_counter_path_2
            reboot_causes = reboot_cause_manager.summarize_reboot_causes()

            # Then
            assert reboot_causes == []

    def test_summarize_reboot_causes_keeps_all_records_on_invalid_fault_rule(self, reboot_cause_manager_module):
        # Given - DPM1 has a rail rule without vh_uv_value; DPM2 decodes a specific cause.
        DPM_1_RECORDS = [create_raw_adm1266_blackbox_record(uid=1, powerup_counter=10)]
        DPM_2_RECORDS = [create_raw_adm1266_blackbox_record(uid=1, powerup_counter=10, pdio_in=0x0004)]
        with (
            temp_file(content=b"".join(DPM_1_RECORDS)) as nvmem_path_1,
            temp_file(content=b"".join(DPM_2_RECORDS)) as nvmem_path_2,
            temp_file(content="11") as powerup_counter_path_1,
            temp_file(content="11") as powerup_counter_path_2,
        ):
            pddf_plugin_data = {
                "DPM": {
                    "test-dpm1": {
                        "type": "adm1266",
                        "dpm": "DPM1",
                        "dpm_signal_to_fault_cause": [
                            {
                                "pdio_mask": "0x0000", "gpio_mask": "0x0000",
                                "pdio_value": "0x0000", "gpio_value": "0x0000",
                                "vh_uv_mask": "0x1",
                                "hw_cause": "MAIN_12V_LOSS",
                                "hw_desc": "Loss of 12V power from PSU",
                                "reboot_cause": "REBOOT_CAUSE_POWER_LOSS",
                            },
                        ],
                    },
                    "test-dpm2": {
                        "type": "adm1266",
                        "dpm": "DPM2",
                        "dpm_signal_to_fault_cause": [
                            {
                                "pdio_mask": "0x0004", "gpio_mask": "0x0000",
                                "pdio_value": "0x0004", "gpio_value": "0x0000",
                                "hw_cause": "CPU_PWR_BAD",
                                "hw_desc": "CPU power bad",
                                "reboot_cause": "REBOOT_CAUSE_HARDWARE_OTHER",
                            },
                        ],
                    },
                }
            }
            pddf_data = {
                "DPM1": {"i2c": {"topo_info": {"parent_bus": "0x0", "dev_addr": "0x40"}}},
                "DPM2": {"i2c": {"topo_info": {"parent_bus": "0x0", "dev_addr": "0x41"}}},
            }
            reboot_cause_manager = reboot_cause_manager_module.RebootCauseManager(pddf_data, pddf_plugin_data)
            for dpm in reboot_cause_manager._dpm_devices:
                if dpm.get_name() == "test-dpm1":
                    dpm._nvmem_path = nvmem_path_1
                    dpm._powerup_counter_path = powerup_counter_path_1
                elif dpm.get_name() == "test-dpm2":
                    dpm._nvmem_path = nvmem_path_2
                    dpm._powerup_counter_path = powerup_counter_path_2

            # When
            with patch.object(reboot_cause_manager_module.logger, "log_error") as log_error:
                reboot_causes = reboot_cause_manager.summarize_reboot_causes()

            # Then - no HW cause, the traceback is logged, and neither DPM is cleared.
            assert reboot_causes == []
            log_error.assert_called_once()
            assert "Traceback" in log_error.call_args.args[0]
            assert "KeyError: 'vh_uv_value'" in log_error.call_args.args[0]
            for nvmem_path, records in ((nvmem_path_1, DPM_1_RECORDS), (nvmem_path_2, DPM_2_RECORDS)):
                with open(nvmem_path, "rb") as f:
                    assert f.read() == b"".join(records)

    def test_summarize_reboot_causes_sw_and_hw(self, reboot_cause_manager_module):
        # Given
        DPM_RECORDS = [
            create_raw_adm1266_blackbox_record(
                uid=555,
                powerup_counter=1,
                pdio_in=0b0000_0000_0100_0001,  # PDI7, PDI1
                timestamp=datetime.timedelta(seconds=70),
            ),
        ]
        FULL_SW_CAUSE = (
            "User issued 'reboot' command [User: admin, Time: Thu Oct  2 11:22:56 PM UTC 2025]"
        )
        with (
            temp_file(content=FULL_SW_CAUSE) as sw_reboot_cause_filepath,
            temp_file(content=b"".join(DPM_RECORDS)) as nvmem_path,
            temp_file(content="2") as powerup_counter_path,
        ):
            pddf_plugin_data = {
                "REBOOT_CAUSE": {"reboot_cause_file": sw_reboot_cause_filepath},
                "DPM": {
                    "test-dpm": {
                        "type": "adm1266",
                        "dpm": "DPM",
                        "dpm_signal_to_fault_cause": [
                            {
                                "pdio_mask": "0b0000_0000_0100_0000",  # PDI7
                                "gpio_mask": "0b0000_0000_0000_0000",
                                "pdio_value": "0b0000_0000_0100_0000",  # PDI7
                                "gpio_value": "0b0000_0000_0000_0000",
                                "hw_cause": "HW_CAUSE_OF_PDI7",
                                "hw_desc": "HW_DESC_OF_PDI7",
                                "reboot_cause": "REBOOT_CAUSE_OF_PDI7",
                            },
                        ],
                    }
                },
            }
            # When
            pddf_data = {"DPM": {"i2c": {"topo_info": {"parent_bus": "0x0", "dev_addr": "0x40"}}}}
            reboot_cause_manager = reboot_cause_manager_module.RebootCauseManager(pddf_data, pddf_plugin_data)
            # Override the calculated paths with our temp files for testing
            for dpm in reboot_cause_manager._dpm_devices:
                if dpm.get_name() == "test-dpm":
                    dpm._nvmem_path = nvmem_path
                    dpm._powerup_counter_path = powerup_counter_path
                    if 'rtc_epoch_offset_path' in locals():
                        dpm._rtc_epoch_offset_path = rtc_epoch_offset_path
            reboot_causes = reboot_cause_manager.summarize_reboot_causes()

            # Then
            assert reboot_causes == [
                reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.SOFTWARE,
                    source="SW",
                    timestamp=datetime.datetime(
                        2025, 10, 2, 23, 22, 56, tzinfo=datetime.timezone.utc
                    ),
                    cause="reboot",
                    description=FULL_SW_CAUSE,
                    chassis_reboot_cause_category="REBOOT_CAUSE_NON_HARDWARE",
                ),
                reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.HARDWARE,
                    source="test-dpm",
                    timestamp=datetime.timedelta(seconds=70),
                    cause="HW_CAUSE_OF_PDI7",
                    description="HW_DESC_OF_PDI7",
                    chassis_reboot_cause_category="REBOOT_CAUSE_OF_PDI7",
                ),
            ]

    def test_summarize_reboot_causes_sw_and_unknown_hw(self, reboot_cause_manager_module):
        # Given
        FULL_SW_CAUSE = "Kernel Panic [Time: Thu Oct  21 11:22:59 PM UTC 2025]"
        DPM_RECORDS = [
            create_raw_adm1266_blackbox_record(uid=555, powerup_counter=1),  # No PDI/faults
        ]
        with (
            temp_file(content=FULL_SW_CAUSE) as sw_reboot_cause_filepath,
            temp_file(content=b"".join(DPM_RECORDS)) as nvmem_path,
            temp_file(content="2") as powerup_counter_path,
        ):
            pddf_plugin_data = {
                "REBOOT_CAUSE": {"reboot_cause_file": sw_reboot_cause_filepath},
                "DPM": {
                    "test-dpm": {
                        "type": "adm1266",
                        "dpm": "DPM",
                        "dpm_signal_to_fault_cause": [],
                    }
                },
            }
            # When
            pddf_data = {"DPM": {"i2c": {"topo_info": {"parent_bus": "0x0", "dev_addr": "0x40"}}}}
            reboot_cause_manager = reboot_cause_manager_module.RebootCauseManager(pddf_data, pddf_plugin_data)
            # Override the calculated paths with our temp files for testing
            for dpm in reboot_cause_manager._dpm_devices:
                if dpm.get_name() == "test-dpm":
                    dpm._nvmem_path = nvmem_path
                    dpm._powerup_counter_path = powerup_counter_path
                    if 'rtc_epoch_offset_path' in locals():
                        dpm._rtc_epoch_offset_path = rtc_epoch_offset_path
            reboot_causes = reboot_cause_manager.summarize_reboot_causes()

            # Then
            assert reboot_causes == [
                reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.SOFTWARE,
                    source="SW",
                    timestamp=datetime.datetime(
                        2025, 10, 21, 23, 22, 59, tzinfo=datetime.timezone.utc
                    ),
                    cause="Kernel Panic",
                    description=FULL_SW_CAUSE,
                    chassis_reboot_cause_category="REBOOT_CAUSE_NON_HARDWARE",
                ),
                reboot_cause_manager_module.UNKNOWN_HW_REBOOT_CAUSE,
            ]

    def test_fill_in_missing_and_align_powerups(self, reboot_cause_manager_module):
        # Given
        #   - max_powerup = 65535
        #   - DPM1: [65531, 1, 2];     current_powerup = 5
        #   - DPM2: [65534, 2, 5, 6];  current_powerup = 6
        #   - DPM3: [];                current_powerup = 1
        #   - Notes: powerup numbers of DPM1 and DPM2 are independent.
        # Should return:
        #   - 9 power cycles (as evidenced from DPM1)
        #   - DPM1: [65531, None, None, None, None, 1, 2, None, None]
        #   - DPM2: [None, None, 65534, None, None, 2, None, None, 5]
        #   - DPM3: [None, None, None, None, None, None, None, None, None]
        dpm_1 = create_autospec(reboot_cause_manager_module.DpmBase)
        dpm_2 = create_autospec(reboot_cause_manager_module.DpmBase)
        dpm_3 = create_autospec(reboot_cause_manager_module.DpmBase)
        dpm_1.max_powerup_counter.return_value = 65535
        dpm_2.max_powerup_counter.return_value = 65535
        dpm_3.max_powerup_counter.return_value = 65535
        dpm_1.get_powerup_counter.return_value = 5
        dpm_2.get_powerup_counter.return_value = 6
        dpm_3.get_powerup_counter.return_value = 1

        DPM_1_POWERUPS = [
            reboot_cause_manager_module.DpmPowerUpEntry(
                powerup_counter=65531,
                power_fault_cause=None,
                dpm_records=[],
            ),
            reboot_cause_manager_module.DpmPowerUpEntry(
                powerup_counter=1,
                power_fault_cause=None,
                dpm_records=[],
            ),
            reboot_cause_manager_module.DpmPowerUpEntry(
                powerup_counter=2,
                power_fault_cause=None,
                dpm_records=[],
            ),
        ]
        DPM_2_POWERUPS = [
            reboot_cause_manager_module.DpmPowerUpEntry(
                powerup_counter=65534,
                power_fault_cause=None,
                dpm_records=[],
            ),
            reboot_cause_manager_module.DpmPowerUpEntry(
                powerup_counter=2,
                power_fault_cause=None,
                dpm_records=[],
            ),
            reboot_cause_manager_module.DpmPowerUpEntry(
                powerup_counter=5,
                power_fault_cause=None,
                dpm_records=[],
            ),
            reboot_cause_manager_module.DpmPowerUpEntry(
                powerup_counter=6,
                power_fault_cause=None,
                dpm_records=[],
            ),
        ]
        DPM_3_POWERUPS = []
        dpm_to_powerups = {
            dpm_1: DPM_1_POWERUPS,
            dpm_2: DPM_2_POWERUPS,
            dpm_3: DPM_3_POWERUPS,
        }

        # When
        result, num_power_cycles = reboot_cause_manager_module.fill_in_missing_and_align_powerups(
            dpm_to_powerups
        )

        # Then
        assert num_power_cycles == 9
        assert result == {
            dpm_1: [
                DPM_1_POWERUPS[0],  # 65531
                None,  # 65532
                None,  # 65533
                None,  # 65534
                None,  # 65535
                DPM_1_POWERUPS[1],  # 1
                DPM_1_POWERUPS[2],  # 2
                None,  # 3
                None,  # 4
            ],
            dpm_2: [
                None,  # 65532
                None,  # 65533
                DPM_2_POWERUPS[0],  # 65534
                None,  # 65535
                None,  # 1
                DPM_2_POWERUPS[1],  # 2
                None,  # 3
                None,  # 4
                DPM_2_POWERUPS[2],  # 5
            ],
            dpm_3: [
                None,  # 65527
                None,  # 65528
                None,  # 65529
                None,  # 65530
                None,  # 65531
                None,  # 65532
                None,  # 65533
                None,  # 65534
                None,  # 65535
            ],
        }

    def test_fill_in_missing_and_align_powerups_and_squash_dpm_powerups(
        self, reboot_cause_manager_module
    ):
        # Given
        #   - max_powerup = 65535
        #   - DPM1: [65533, 65534, 65535, 1, 2]; current_powerup = 3
        #   - DPM2: [6, 8];                      current_powerup = 10
        # Which means:
        #   - DPM1: [FAULT (p=65533), unknown (p=65534), FAULT (p=65535), unknown (p=1), FAULT (p=2)]
        #   - DPM2: [unknown (p=5),   FAULT (p=6),       unknown (p=7),   FAULT   (p=8), unknown (p=9)]
        dpm_1 = create_autospec(reboot_cause_manager_module.DpmBase)
        dpm_2 = create_autospec(reboot_cause_manager_module.DpmBase)
        dpm_1.max_powerup_counter.return_value = 65535
        dpm_2.max_powerup_counter.return_value = 65535
        dpm_1.get_powerup_counter.return_value = 3
        dpm_2.get_powerup_counter.return_value = 10

        DPM_1_POWERUPS = [
            reboot_cause_manager_module.DpmPowerUpEntry(
                powerup_counter=65533,
                power_fault_cause=reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.HARDWARE,
                    source="test-dpm-1",
                    timestamp=datetime.datetime(2025, 10, 1, 2, 3, 4, tzinfo=datetime.timezone.utc),
                    cause="HW_CAUSE_DPM1_P65533",
                    description="HW_DESC_DPM1_P65533",
                    chassis_reboot_cause_category="REBOOT_CAUSE_DPM1_P65533",
                ),
                dpm_records=[],
            ),
            reboot_cause_manager_module.DpmPowerUpEntry(
                powerup_counter=65534,
                power_fault_cause=None,
                dpm_records=[],
            ),
            reboot_cause_manager_module.DpmPowerUpEntry(
                powerup_counter=65535,
                power_fault_cause=reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.HARDWARE,
                    source="test-dpm-1",
                    timestamp=datetime.datetime(2025, 10, 1, 4, 5, 6, tzinfo=datetime.timezone.utc),
                    cause="HW_CAUSE_DPM1_P65535",
                    description="HW_DESC_DPM1_P65535",
                    chassis_reboot_cause_category="REBOOT_CAUSE_DPM1_P65535",
                ),
                dpm_records=[],
            ),
            reboot_cause_manager_module.DpmPowerUpEntry(
                powerup_counter=1,
                power_fault_cause=None,
                dpm_records=[],
            ),
            reboot_cause_manager_module.DpmPowerUpEntry(
                powerup_counter=2,
                power_fault_cause=reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.HARDWARE,
                    source="test-dpm-1",
                    timestamp=datetime.datetime(2025, 10, 1, 7, 8, 9, tzinfo=datetime.timezone.utc),
                    cause="HW_CAUSE_DPM1_P2",
                    description="HW_DESC_DPM1_P2",
                    chassis_reboot_cause_category="REBOOT_CAUSE_DPM1_P2",
                ),
                dpm_records=[],
            ),
        ]
        DPM_2_POWERUPS = [
            reboot_cause_manager_module.DpmPowerUpEntry(
                powerup_counter=6,
                power_fault_cause=reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.HARDWARE,
                    source="test-dpm-1",
                    timestamp=datetime.datetime(2025, 10, 1, 3, 4, 5, tzinfo=datetime.timezone.utc),
                    cause="HW_CAUSE_DPM2_P6",
                    description="HW_DESC_DPM2_P6",
                    chassis_reboot_cause_category="REBOOT_CAUSE_DPM2_P6",
                ),
                dpm_records=[],
            ),
            reboot_cause_manager_module.DpmPowerUpEntry(
                powerup_counter=8,
                power_fault_cause=reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.HARDWARE,
                    source="test-dpm-1",
                    timestamp=datetime.datetime(2025, 10, 1, 5, 6, 7, tzinfo=datetime.timezone.utc),
                    cause="HW_CAUSE_DPM2_P8",
                    description="HW_DESC_DPM2_P8",
                    chassis_reboot_cause_category="REBOOT_CAUSE_DPM2_P8",
                ),
                dpm_records=[],
            ),
        ]
        dpm_to_powerups = {
            dpm_1: DPM_1_POWERUPS,
            dpm_2: DPM_2_POWERUPS,
        }

        # When
        result, num_power_cycles = reboot_cause_manager_module.fill_in_missing_and_align_powerups(
            dpm_to_powerups
        )

        # Then
        assert num_power_cycles == 5
        assert result == {
            dpm_1: [
                DPM_1_POWERUPS[0],
                DPM_1_POWERUPS[1],
                DPM_1_POWERUPS[2],
                DPM_1_POWERUPS[3],
                DPM_1_POWERUPS[4],
            ],
            dpm_2: [
                None,
                DPM_2_POWERUPS[0],
                None,
                DPM_2_POWERUPS[1],
                None,
            ],
        }

        # And When
        causes = reboot_cause_manager_module.squash_dpms_powerups_to_cause_per_reboot(
            dpm_to_powerups
        )

        # Then
        assert causes == [
            DPM_1_POWERUPS[0].power_fault_cause,
            DPM_2_POWERUPS[0].power_fault_cause,
            DPM_1_POWERUPS[2].power_fault_cause,
            DPM_2_POWERUPS[1].power_fault_cause,
            DPM_1_POWERUPS[4].power_fault_cause,
        ]

    def test_merge_sw_and_hw_causes(self, reboot_cause_manager_module):
        # Given
        DPM_RECORDS = [
            create_raw_adm1266_blackbox_record(
                uid=555,
                powerup_counter=1,
                pdio_in=0b0000_0000_0100_0001,  # PDI7, PDI1
                timestamp=datetime.datetime(2025, 10, 2, 9, 10, 11, tzinfo=datetime.timezone.utc),
            ),
            create_raw_adm1266_blackbox_record(
                uid=556,
                powerup_counter=2,
                pdio_in=0b0000_0000_0100_0000,  # PDI7
                timestamp=datetime.datetime(2025, 10, 3, 9, 10, 11, tzinfo=datetime.timezone.utc),
            ),
        ]
        FULL_SW_CAUSE = (
            "User issued 'reboot' command [User: admin, Time: Thu Oct  2 11:22:56 PM UTC 2025]"
        )
        with (
            temp_file(content=FULL_SW_CAUSE) as sw_reboot_cause_filepath,
            temp_file(content=b"".join(DPM_RECORDS)) as nvmem_path,
            temp_file(content="") as rtc_epoch_offset_path,
            temp_file(content="3") as powerup_counter_path,
        ):
            pddf_plugin_data = {
                "REBOOT_CAUSE": {"reboot_cause_file": sw_reboot_cause_filepath},
                "DPM": {
                    "test-dpm": {
                        "type": "adm1266",
                        "dpm": "DPM",
                        "dpm_signal_to_fault_cause": [
                            {
                                "pdio_mask": "0b0000_0000_0100_0000",  # PDI7
                                "gpio_mask": "0b0000_0000_0000_0000",
                                "pdio_value": "0b0000_0000_0100_0000",  # PDI7
                                "gpio_value": "0b0000_0000_0000_0000",
                                "hw_cause": "HW_CAUSE_OF_PDI7",
                                "hw_desc": "HW_DESC_OF_PDI7",
                                "reboot_cause": "REBOOT_CAUSE_OF_PDI7",
                            },
                        ],
                    }
                },
            }
            # When
            pddf_data = {"DPM": {"i2c": {"topo_info": {"parent_bus": "0x0", "dev_addr": "0x40"}}}}
            reboot_cause_manager = reboot_cause_manager_module.RebootCauseManager(pddf_data, pddf_plugin_data)
            # Override the calculated paths with our temp files for testing
            for dpm in reboot_cause_manager._dpm_devices:
                if dpm.get_name() == "test-dpm":
                    dpm._nvmem_path = nvmem_path
                    dpm._powerup_counter_path = powerup_counter_path
                    if 'rtc_epoch_offset_path' in locals():
                        dpm._rtc_epoch_offset_path = rtc_epoch_offset_path
            reboot_causes = reboot_cause_manager.summarize_reboot_causes()

            # Then
            assert reboot_causes == [
                reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.HARDWARE,
                    source="test-dpm",
                    timestamp=datetime.datetime(
                        2025, 10, 2, 9, 10, 11, tzinfo=datetime.timezone.utc
                    ),
                    cause="HW_CAUSE_OF_PDI7",
                    description="HW_DESC_OF_PDI7",
                    chassis_reboot_cause_category="REBOOT_CAUSE_OF_PDI7",
                ),
                reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.SOFTWARE,
                    source="SW",
                    timestamp=datetime.datetime(
                        2025, 10, 2, 23, 22, 56, tzinfo=datetime.timezone.utc
                    ),
                    cause="reboot",
                    description=FULL_SW_CAUSE,
                    chassis_reboot_cause_category="REBOOT_CAUSE_NON_HARDWARE",
                ),
                reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.HARDWARE,
                    source="test-dpm",
                    timestamp=datetime.datetime(
                        2025, 10, 3, 9, 10, 11, tzinfo=datetime.timezone.utc
                    ),
                    cause="HW_CAUSE_OF_PDI7",
                    description="HW_DESC_OF_PDI7",
                    chassis_reboot_cause_category="REBOOT_CAUSE_OF_PDI7",
                ),
            ]

    def _hw_cause(self, reboot_cause_manager_module, source, cause, is_fallback=False, no_powerup_event=False):
        return reboot_cause_manager_module.RebootCause(
            type=reboot_cause_manager_module.RebootCause.Type.HARDWARE,
            source=source,
            timestamp=datetime.timedelta(seconds=1),
            cause=cause,
            description=f"{cause}_DESC",
            chassis_reboot_cause_category="REBOOT_CAUSE_HARDWARE_OTHER",
            is_fallback=is_fallback,
            no_powerup_event=no_powerup_event,
        )

    def test_pick_power_fault_cause(self, reboot_cause_manager_module):
        fallback = self._hw_cause(reboot_cause_manager_module, "dpm", "FALLBACK", is_fallback=True)
        specific = self._hw_cause(reboot_cause_manager_module, "dpm", "SPECIFIC")
        later_fallback = self._hw_cause(reboot_cause_manager_module, "dpm", "LATER", is_fallback=True)
        pick = reboot_cause_manager_module.pick_power_fault_cause

        assert pick([None, fallback, specific]) is specific
        assert pick([fallback, None, later_fallback]) is fallback
        assert pick([None, None]) is None
        assert pick([]) is None

    def test_squash_dpm_powerups_prefers_a_specific_cause_from_a_later_dpm(
        self, reboot_cause_manager_module
    ):
        dpm_1 = create_autospec(reboot_cause_manager_module.DpmBase)
        dpm_2 = create_autospec(reboot_cause_manager_module.DpmBase)
        for dpm in (dpm_1, dpm_2):
            dpm.max_powerup_counter.return_value = 65535
            dpm.get_powerup_counter.return_value = 3
        fallback = self._hw_cause(reboot_cause_manager_module, "dpm-1", "MAIN_12V_LOSS", is_fallback=True)
        specific = self._hw_cause(reboot_cause_manager_module, "dpm-2", "CPU_PWR_BAD")
        dpm_to_powerups = {
            dpm_1: [
                reboot_cause_manager_module.DpmPowerUpEntry(1, fallback, []),
                reboot_cause_manager_module.DpmPowerUpEntry(2, fallback, []),
            ],
            dpm_2: [
                reboot_cause_manager_module.DpmPowerUpEntry(1, specific, []),
                reboot_cause_manager_module.DpmPowerUpEntry(2, None, []),
            ],
        }

        causes = reboot_cause_manager_module.squash_dpms_powerups_to_cause_per_reboot(dpm_to_powerups)

        assert causes == [specific, fallback]

    def test_squash_places_no_powerup_reboots_between_power_cycles(self, reboot_cause_manager_module):
        dpm_1 = create_autospec(reboot_cause_manager_module.DpmBase)
        dpm_2 = create_autospec(reboot_cause_manager_module.DpmBase)
        for dpm, current in ((dpm_1, 12), (dpm_2, 7)):
            dpm.max_powerup_counter.return_value = 65535
            dpm.get_powerup_counter.return_value = current
        reset_a, reset_b, reset_c = (
            self._hw_cause(reboot_cause_manager_module, "dpm-1", name, no_powerup_event=True)
            for name in ("RESET_A", "RESET_B", "RESET_C")
        )
        chassis = self._hw_cause(reboot_cause_manager_module, "dpm-2", "CHASSIS")
        Entry = reboot_cause_manager_module.DpmPowerUpEntry
        dpm_to_powerups = {
            dpm_1: [Entry(11, None, [], [reset_a]), Entry(12, None, [], [reset_b, reset_c])],
            dpm_2: [Entry(6, chassis, []), Entry(7, None, [])],
        }

        causes = reboot_cause_manager_module.squash_dpms_powerups_to_cause_per_reboot(dpm_to_powerups)

        assert causes == [reset_a, chassis, reset_b, reset_c]

    def test_squash_reports_no_powerup_reboots_without_any_power_cycle(self, reboot_cause_manager_module):
        dpm_1 = create_autospec(reboot_cause_manager_module.DpmBase)
        dpm_2 = create_autospec(reboot_cause_manager_module.DpmBase)
        for dpm in (dpm_1, dpm_2):
            dpm.max_powerup_counter.return_value = 65535
            dpm.get_powerup_counter.return_value = 20
        reset = self._hw_cause(reboot_cause_manager_module, "dpm-1", "RESET", no_powerup_event=True)
        echo = self._hw_cause(reboot_cause_manager_module, "dpm-2", "RESET_ECHO", no_powerup_event=True)
        Entry = reboot_cause_manager_module.DpmPowerUpEntry
        dpm_to_powerups = {
            dpm_1: [Entry(20, None, [], [reset])],
            dpm_2: [Entry(20, None, [], [echo])],
        }

        causes = reboot_cause_manager_module.squash_dpms_powerups_to_cause_per_reboot(dpm_to_powerups)

        assert causes == [reset]

    def _sw_cause(self, reboot_cause_manager_module, timestamp, cause="reboot"):
        return reboot_cause_manager_module.RebootCause(
            type=reboot_cause_manager_module.RebootCause.Type.SOFTWARE,
            source="SW",
            timestamp=timestamp,
            cause=cause,
            description=cause,
            chassis_reboot_cause_category="REBOOT_CAUSE_NON_HARDWARE",
        )

    def test_sw_reboot_absorbs_its_switch_host_reset_logged_before_the_dpm_clock_was_set(
        self, reboot_cause_manager_module
    ):
        rcm = reboot_cause_manager_module
        untimed_reset = self._hw_cause(rcm, "dpm", "RESET", no_powerup_event=True)
        sw = self._sw_cause(rcm, datetime.datetime(2025, 3, 4, tzinfo=datetime.timezone.utc))

        assert rcm.squash_sw_and_hw_causes([sw, untimed_reset]) == [sw]

    @pytest.mark.parametrize("reset_after_sw_s", [-2, 0, 3])
    def test_sw_reboot_absorbs_its_switch_host_reset_despite_clock_skew(
        self, reboot_cause_manager_module, reset_after_sw_s
    ):
        rcm = reboot_cause_manager_module
        at = datetime.datetime(2025, 3, 4, 5, 6, 7, tzinfo=datetime.timezone.utc)
        earlier = dataclasses.replace(
            self._hw_cause(rcm, "dpm", "EARLIER"), timestamp=at - datetime.timedelta(minutes=20)
        )
        reset = dataclasses.replace(
            self._hw_cause(rcm, "dpm", "RESET", no_powerup_event=True),
            timestamp=at + datetime.timedelta(seconds=reset_after_sw_s),
        )
        sw = self._sw_cause(rcm, at)

        causes = rcm.squash_sw_and_hw_causes(rcm.merge_sw_and_hw_causes(sw, [earlier, reset]))

        assert causes == [earlier, sw]

    def test_sw_reboot_without_a_time_goes_before_a_switch_host_reset(self, reboot_cause_manager_module):
        rcm = reboot_cause_manager_module
        reset = dataclasses.replace(
            self._hw_cause(rcm, "dpm", "RESET", no_powerup_event=True),
            timestamp=datetime.datetime(2025, 3, 4, tzinfo=datetime.timezone.utc),
        )
        sw = self._sw_cause(rcm, rcm.UNKNOWN_TIMESTAMP, cause="Watchdog")

        assert rcm.merge_sw_and_hw_causes(sw, [reset]) == [sw, reset]

    def test_squash_sw_and_hw_causes(self, reboot_cause_manager_module):
        # Given
        FULL_SW_CAUSE = (
            "User issued 'reboot' command [User: admin, Time: Thu Oct  2 11:22:56 PM UTC 2025]"
        )
        DPM_RECORDS = [
            create_raw_adm1266_blackbox_record(
                uid=555,
                powerup_counter=1,
                pdio_in=0b0000_0001_0000_0000,  # PDI9
                timestamp=datetime.datetime(
                    2025, 10, 2, 23, 24, 56, tzinfo=datetime.timezone.utc  # 2 mins after SW reboot
                ),
            ),
        ]
        with (
            temp_file(content=FULL_SW_CAUSE) as sw_reboot_cause_filepath,
            temp_file(content=b"".join(DPM_RECORDS)) as nvmem_path,
            temp_file(content="") as rtc_epoch_offset_path,
            temp_file(content="2") as powerup_counter_path,
        ):
            pddf_plugin_data = {
                "REBOOT_CAUSE": {"reboot_cause_file": sw_reboot_cause_filepath},
                "DPM": {
                    "test-dpm": {
                        "type": "adm1266",
                        "dpm": "DPM",
                        "dpm_signal_to_fault_cause": [
                            {
                                "pdio_mask": "0b0000_0001_0000_0000",  # PDI9
                                "gpio_mask": "0b0000_0000_0000_0000",
                                "pdio_value": "0b0000_0001_0000_0000",  # PDI9
                                "gpio_value": "0b0000_0000_0000_0000",
                                "hw_cause": "CPU_CMD_PCYC",
                                "hw_desc": "CPU card commanded power cycle",
                                "reboot_cause": "REBOOT_CAUSE_POWER_LOSS",
                            },
                        ],
                    }
                },
            }
            # When
            pddf_data = {"DPM": {"i2c": {"topo_info": {"parent_bus": "0x0", "dev_addr": "0x40"}}}}
            reboot_cause_manager = reboot_cause_manager_module.RebootCauseManager(pddf_data, pddf_plugin_data)
            # Override the calculated paths with our temp files for testing
            for dpm in reboot_cause_manager._dpm_devices:
                if dpm.get_name() == "test-dpm":
                    dpm._nvmem_path = nvmem_path
                    dpm._powerup_counter_path = powerup_counter_path
                    if 'rtc_epoch_offset_path' in locals():
                        dpm._rtc_epoch_offset_path = rtc_epoch_offset_path
            reboot_causes = reboot_cause_manager.summarize_reboot_causes()

            # Then
            assert reboot_causes == [
                reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.SOFTWARE,
                    source="SW",
                    timestamp=datetime.datetime(
                        2025, 10, 2, 23, 22, 56, tzinfo=datetime.timezone.utc
                    ),
                    cause="reboot",
                    description=FULL_SW_CAUSE,
                    chassis_reboot_cause_category="REBOOT_CAUSE_NON_HARDWARE",
                ),
            ]

    def test_squash_sw_and_hw_causes_kernel_panic(self, reboot_cause_manager_module):
        # Given
        FULL_SW_CAUSE = (
            "Kernel Panic - Out of memory [Time: Thu Oct  21 11:22:59 PM UTC 2025]"
        )
        DPM_RECORDS = [
            create_raw_adm1266_blackbox_record(
                uid=555,
                powerup_counter=1,
                pdio_in=0b0000_0001_0000_0000,  # PDI9
                timestamp=datetime.datetime(
                    2025, 10, 21, 23, 23, 9, tzinfo=datetime.timezone.utc  # 10 seconds after Kernel Panic
                ),
            ),
        ]
        with (
            temp_file(content=FULL_SW_CAUSE) as sw_reboot_cause_filepath,
            temp_file(content=b"".join(DPM_RECORDS)) as nvmem_path,
            temp_file(content="") as rtc_epoch_offset_path,
            temp_file(content="2") as powerup_counter_path,
        ):
            pddf_plugin_data = {
                "REBOOT_CAUSE": {"reboot_cause_file": sw_reboot_cause_filepath},
                "DPM": {
                    "test-dpm": {
                        "type": "adm1266",
                        "dpm": "DPM",
                        "dpm_signal_to_fault_cause": [
                            {
                                "pdio_mask": "0b0000_0001_0000_0000",  # PDI9
                                "gpio_mask": "0b0000_0000_0000_0000",
                                "pdio_value": "0b0000_0001_0000_0000",  # PDI9
                                "gpio_value": "0b0000_0000_0000_0000",
                                "hw_cause": "CPU_CMD_PCYC",
                                "hw_desc": "CPU card commanded power cycle",
                                "reboot_cause": "REBOOT_CAUSE_POWER_LOSS",
                            },
                        ],
                    }
                },
            }
            # When
            pddf_data = {"DPM": {"i2c": {"topo_info": {"parent_bus": "0x0", "dev_addr": "0x40"}}}}
            reboot_cause_manager = reboot_cause_manager_module.RebootCauseManager(pddf_data, pddf_plugin_data)
            # Override the calculated paths with our temp files for testing
            for dpm in reboot_cause_manager._dpm_devices:
                if dpm.get_name() == "test-dpm":
                    dpm._nvmem_path = nvmem_path
                    dpm._powerup_counter_path = powerup_counter_path
                    if 'rtc_epoch_offset_path' in locals():
                        dpm._rtc_epoch_offset_path = rtc_epoch_offset_path
            reboot_causes = reboot_cause_manager.summarize_reboot_causes()

            # Then
            assert reboot_causes == [
                reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.SOFTWARE,
                    source="SW",
                    timestamp=datetime.datetime(
                        2025, 10, 21, 23, 22, 59, tzinfo=datetime.timezone.utc
                    ),
                    cause="Kernel Panic - Out of memory",
                    description=FULL_SW_CAUSE,
                    chassis_reboot_cause_category="REBOOT_CAUSE_NON_HARDWARE",
                ),
            ]

    def test_squash_sw_and_hw_causes_longer_than_3m_10s(self, reboot_cause_manager_module):
        # Given
        FULL_SW_CAUSE = (
            "User issued 'reboot' command [User: admin, Time: Thu Oct  2 11:22:56 PM UTC 2025]"
        )
        DPM_RECORDS = [
            create_raw_adm1266_blackbox_record(
                uid=555,
                powerup_counter=1,
                pdio_in=0b0000_0001_0000_0000,  # PDI9
                timestamp=datetime.datetime(
                    2025, 10, 2, 23, 26, 7, tzinfo=datetime.timezone.utc  # 3 mins 11s after SW reboot
                ),
            ),
        ]
        with (
            temp_file(content=FULL_SW_CAUSE) as sw_reboot_cause_filepath,
            temp_file(content=b"".join(DPM_RECORDS)) as nvmem_path,
            temp_file(content="") as rtc_epoch_offset_path,
            temp_file(content="2") as powerup_counter_path,
        ):
            pddf_plugin_data = {
                "REBOOT_CAUSE": {"reboot_cause_file": sw_reboot_cause_filepath},
                "DPM": {
                    "test-dpm": {
                        "type": "adm1266",
                        "dpm": "DPM",
                        "dpm_signal_to_fault_cause": [
                            {
                                "pdio_mask": "0b0000_0001_0000_0000",  # PDI9
                                "gpio_mask": "0b0000_0000_0000_0000",
                                "pdio_value": "0b0000_0001_0000_0000",  # PDI9
                                "gpio_value": "0b0000_0000_0000_0000",
                                "hw_cause": "CPU_CMD_PCYC",
                                "hw_desc": "CPU card commanded power cycle",
                                "reboot_cause": "REBOOT_CAUSE_POWER_LOSS",
                            },
                        ],
                    }
                },
            }
            # When
            pddf_data = {"DPM": {"i2c": {"topo_info": {"parent_bus": "0x0", "dev_addr": "0x40"}}}}
            reboot_cause_manager = reboot_cause_manager_module.RebootCauseManager(pddf_data, pddf_plugin_data)
            # Override the calculated paths with our temp files for testing
            for dpm in reboot_cause_manager._dpm_devices:
                if dpm.get_name() == "test-dpm":
                    dpm._nvmem_path = nvmem_path
                    dpm._powerup_counter_path = powerup_counter_path
                    if 'rtc_epoch_offset_path' in locals():
                        dpm._rtc_epoch_offset_path = rtc_epoch_offset_path
            reboot_causes = reboot_cause_manager.summarize_reboot_causes()

            # Then
            assert reboot_causes == [
                reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.SOFTWARE,
                    source="SW",
                    timestamp=datetime.datetime(
                        2025, 10, 2, 23, 22, 56, tzinfo=datetime.timezone.utc
                    ),
                    cause="reboot",
                    description=FULL_SW_CAUSE,
                    chassis_reboot_cause_category="REBOOT_CAUSE_NON_HARDWARE",
                ),
                reboot_cause_manager_module.RebootCause(
                    type=reboot_cause_manager_module.RebootCause.Type.HARDWARE,
                    source="test-dpm",
                    timestamp=datetime.datetime(
                        2025, 10, 2, 23, 26, 7, tzinfo=datetime.timezone.utc
                    ),
                    cause="CPU_CMD_PCYC",
                    description="CPU card commanded power cycle",
                    chassis_reboot_cause_category="REBOOT_CAUSE_POWER_LOSS",
                ),
            ]


class TestSwCauseTimeZone:
    """The SW cause time is stamped by `date` in the zone the system had at that moment."""

    # POSIX TZ strings, so the tests need no zoneinfo database.
    UTC_ZONE = "UTC0"
    INDIA = "IST-5:30"

    @pytest.fixture
    def system_zone(self, monkeypatch):
        def set_zone(zone):
            monkeypatch.setenv("TZ", zone)
            time.tzset()

        yield set_zone
        monkeypatch.undo()
        time.tzset()

    @pytest.fixture
    def real_dateutil(self, reboot_cause_manager_module, monkeypatch):
        """Replaces the unit tests' stand-in parser, which knows no zone but UTC, with dateutil's."""
        monkeypatch.delitem(sys.modules, "dateutil", raising=False)
        monkeypatch.delitem(sys.modules, "dateutil.parser", raising=False)
        monkeypatch.setattr(reboot_cause_manager_module, "parser", pytest.importorskip("dateutil.parser"))

    @pytest.mark.parametrize(
        "zone, text",
        [
            pytest.param(UTC_ZONE, "Tue Dec 22 05:20:00 PM UTC 2026", id="utc"),
            pytest.param(INDIA, "Tue Dec 22 10:50:00 PM IST 2026", id="system"),
            pytest.param(UTC_ZONE, "Tue Dec 22 09:20:00 PM +04 2026", id="numeric"),
        ],
    )
    def test_time_in_a_zone_dateutil_resolves_is_converted_to_utc(
        self, reboot_cause_manager_module, real_dateutil, system_zone, zone, text
    ):
        system_zone(zone)

        timestamp = reboot_cause_manager_module.parse_timestamp(text)

        assert timestamp == datetime.datetime(2026, 12, 22, 17, 20, tzinfo=datetime.timezone.utc)
        assert timestamp.tzinfo is datetime.timezone.utc

    @pytest.mark.parametrize("parser", ["stand-in", "dateutil"])
    @pytest.mark.parametrize(
        "zone, text, written_at, expected",
        [
            pytest.param(
                UTC_ZONE, "Tue Dec 22 10:50:00 PM IST 2026", datetime.datetime(2026, 12, 22, 17, 20, 4, 900000, tzinfo=datetime.timezone.utc),
                datetime.datetime(2026, 12, 22, 17, 20, 4, tzinfo=datetime.timezone.utc), id="east-of-utc-whole-seconds",
            ),
            pytest.param(
                INDIA, "Tue Dec 22 09:20:00 AM PST 2026", datetime.datetime(2026, 12, 22, 17, 20, 4, tzinfo=datetime.timezone.utc),
                datetime.datetime(2026, 12, 22, 17, 20, 4, tzinfo=datetime.timezone.utc), id="west-of-utc",
            ),
            pytest.param(
                UTC_ZONE, "Tue Dec 22 10:50:00 PM IST 2026", None,
                datetime.datetime(2026, 12, 22, 22, 50, tzinfo=datetime.timezone.utc), id="write-time-unknown",
            ),
            pytest.param(
                UTC_ZONE, "Tue Dec 22 10:50:00 PM IST 2026", datetime.datetime(2026, 12, 25, 1, 2, 3, tzinfo=datetime.timezone.utc),
                datetime.datetime(2026, 12, 22, 22, 50, tzinfo=datetime.timezone.utc), id="written-days-later",
            ),
        ],
    )
    def test_time_in_a_zone_dateutil_cannot_resolve_is_the_write_time_else_taken_as_utc(
        self, reboot_cause_manager_module, request, system_zone, parser, zone, text, written_at, expected
    ):
        if parser == "dateutil":
            request.getfixturevalue("real_dateutil")
        system_zone(zone)

        timestamp = reboot_cause_manager_module.parse_timestamp(text, written_at)

        assert timestamp == expected
        assert timestamp.tzinfo is datetime.timezone.utc

    @pytest.mark.parametrize("cycle_after_write_s", [1, 100], ids=["1s-later", "100s-later"])
    def test_sw_reboot_timed_by_its_write_absorbs_its_power_cycle(
        self, reboot_cause_manager_module, system_zone, cycle_after_write_s
    ):
        rcm = reboot_cause_manager_module
        system_zone(self.UTC_ZONE)
        written_at = datetime.datetime(2026, 12, 22, 17, 20, 7, 900000, tzinfo=datetime.timezone.utc)  # 7 s after the stamp
        sw = rcm.RebootCause(
            type=rcm.RebootCause.Type.SOFTWARE, source="SW",
            timestamp=rcm.parse_timestamp("Tue Dec 22 10:50:00 PM IST 2026", written_at), cause="reboot",
            description="reboot", chassis_reboot_cause_category="REBOOT_CAUSE_NON_HARDWARE",
        )
        cycle = rcm.RebootCause(
            type=rcm.RebootCause.Type.HARDWARE, source="dpm",
            timestamp=written_at.replace(microsecond=0) + datetime.timedelta(seconds=cycle_after_write_s), cause="CYCLE",
            description="CYCLE_DESC", chassis_reboot_cause_category="REBOOT_CAUSE_HARDWARE_OTHER",
        )

        assert rcm.squash_sw_and_hw_causes(rcm.merge_sw_and_hw_causes(sw, [cycle])) == [sw]

    @pytest.mark.parametrize(
        "written_at, logged, not_logged, message",
        [
            (datetime.datetime(2026, 12, 22, 17, 20, 4, tzinfo=datetime.timezone.utc), "log_notice", "log_warning", "2026-12-22 17:20:04 UTC"),
            (None, "log_warning", "log_notice", "taking it as UTC"),
        ],
        ids=["write-time", "taken-as-utc"],
    )
    def test_how_the_zone_was_settled_is_logged(
        self, reboot_cause_manager_module, system_zone, written_at, logged, not_logged, message
    ):
        system_zone(self.UTC_ZONE)
        logger = reboot_cause_manager_module.logger

        with (
            patch.object(logger, logged, create=True) as log,
            patch.object(logger, not_logged, create=True) as other_log,
        ):
            reboot_cause_manager_module.parse_timestamp("Tue Dec 22 09:20:00 AM PST 2026", written_at)

        other_log.assert_not_called()
        log.assert_called_once()
        assert message in log.call_args.args[0]

    @pytest.mark.parametrize("text", ["not a time", "0001-01-01T00:00:00+05:30"], ids=["unparsable", "out-of-range"])
    def test_time_that_cannot_be_given_in_utc_is_unknown(self, reboot_cause_manager_module, text):
        assert (
            reboot_cause_manager_module.parse_timestamp(text, datetime.datetime(2026, 12, 22, tzinfo=datetime.timezone.utc))
            == reboot_cause_manager_module.UNKNOWN_TIMESTAMP
        )

    @pytest.mark.parametrize(
        "sw_cause",
        [
            "User issued 'reboot' command [User: admin, Time: Tue Dec 22 10:50:00 PM IST 2026]",
            "Kernel Panic [Time: Tue Dec 22 10:50:00 PM IST 2026]",
        ],
        ids=["reboot", "kernel-panic"],
    )
    def test_sw_cause_stamped_in_another_zone_is_read_in_utc(
        self, reboot_cause_manager_module, system_zone, sw_cause
    ):
        # Given a cause stamped in IST and decoded after the system came up in UTC
        with temp_file(content=sw_cause) as sw_reboot_cause_filepath:
            written_at = datetime.datetime(2026, 12, 22, 17, 20, 3, tzinfo=datetime.timezone.utc).timestamp()
            os.utime(sw_reboot_cause_filepath, (written_at, written_at))
            pddf_plugin_data = {"REBOOT_CAUSE": {"reboot_cause_file": sw_reboot_cause_filepath}}
            reboot_cause_manager = reboot_cause_manager_module.RebootCauseManager({}, pddf_plugin_data)
            system_zone(self.UTC_ZONE)

            sw_cause_read = reboot_cause_manager.summarize_reboot_causes()[0]

        assert sw_cause_read.timestamp == datetime.datetime(2026, 12, 22, 17, 20, 3, tzinfo=datetime.timezone.utc)
        assert reboot_cause_manager_module.timestamp_as_string(sw_cause_read.timestamp) == "2026-12-22 17:20:03 UTC"
