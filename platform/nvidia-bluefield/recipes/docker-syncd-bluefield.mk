#
# SPDX-FileCopyrightText: NVIDIA CORPORATION & AFFILIATES
# Copyright (c) 2024-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

DOCKER_SYNCD_PLATFORM_CODE = bluefield
include $(PLATFORM_PATH)/../template/docker-syncd-trixie.mk

$(DOCKER_SYNCD_BASE)_DEPENDS += $(SYNCD) $(MFT) $(SDN_APPL) $(DPU_SAI) $(MLNX_IPROUTE2)

ifeq ($(ENABLE_ASAN), y)
$(DOCKER_SYNCD_BASE)_DEPENDS += $(SYNCD_DBG)
endif

$(DOCKER_SYNCD_BASE)_DBG_DEPENDS += $(SYNCD_DBG) \
                                $(LIBSWSSCOMMON_DBG) \
                                $(LIBSAIMETADATA_DBG) \
                                $(LIBSAIREDIS_DBG)

ifeq ($(SDK_FROM_SRC), y)
$(DOCKER_SYNCD_BASE)_DBG_DEPENDS += $(DPU_SAI_DBGSYM)
endif

$(DOCKER_SYNCD_BASE)_VERSION = 1.0.0
$(DOCKER_SYNCD_BASE)_PACKAGE_NAME = syncd

$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /var/log/bluefield/sdk-dumps:/var/log/bluefield/sdk-dumps
$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /var/dump/flows/:/var/dump/flows/
# Allow syncd to configure host DPDK hugepages without --privileged.
$(DOCKER_SYNCD_BASE)_RUN_OPT += -v /sys/kernel/mm/hugepages:/sys/kernel/mm/hugepages:rw

# Allow NASA/DPDK to lock its RDMA memory region without --privileged.
$(DOCKER_SYNCD_BASE)_RUN_OPT += --cap-add=IPC_LOCK --ulimit memlock=-1:-1

# Allow mounting all devices without --privileged.
# MST devices currently get a dynamic major, so every device is allowed, similar to mellanox platform syncd.
# VFIO devices match 10:196
# DOCA RDMA devices match 231:*
$(DOCKER_SYNCD_BASE)_RUN_OPT += --device-cgroup-rule='a *:* rwm'

# On ASAN builds LeakSanitizer ptrace-attaches to syncd's own threads when syncd
# stops. With kernel.yama.ptrace_scope=2 that needs CAP_SYS_PTRACE, previously
# provided implicitly by --privileged. Same as swss, bgp and teamd.
ifeq ($(ENABLE_ASAN), y)
$(DOCKER_SYNCD_BASE)_RUN_OPT += --cap-add=SYS_PTRACE
endif
