#
# Copyright (c) 2024-2025 NVIDIA CORPORATION & AFFILIATES.
# Apache-2.0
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

.ONESHELL:
SHELL = /bin/bash
.SHELLFLAGS += -ex

MLXBF_PKA = $(MLXBF_PKA_DRIVER)-1.0
GET_PACKAGE := $(shell pwd)/../recipes/get-soc-package.sh

# The source package's configure script copies the PKA library sources from a
# clone of the Mellanox/pka repository, and clones master if no "pka" directory
# exists. Provide that directory at BFSOC_PKA_COMMIT, the pka commit listed in
# the BFSoC build's bluefield_manifest (read in recipes/bluefield-soc.mk), so the
# build does not change when the repository does. Later commits change
# pka_dev_register_shim(), which the driver in the source package still calls
# with the older arguments.
MLXBF_PKA_LIB_URL = https://github.com/Mellanox/pka.git

$(addprefix $(DEST)/, $(MLXBF_PKA_DRIVER_DKMS)): $(DEST)/% :
	rm -rf ./tmp/
	mkdir ./tmp/
	pushd ./tmp/

	${GET_PACKAGE} ${BSD_BASE_SOURCE_URL} ${MLXBF_PKA}

	pushd ${MLXBF_PKA}  

	# Pin the PKA library sources (see above)
	if [ -z "$(BFSOC_PKA_COMMIT)" ]; then
		echo "No pka commit in $(BSD_BASE_URL)/install/bluefield_manifest" >&2
		exit 1
	fi
	git init -q pka
	git -C pka fetch -q --depth 1 $(MLXBF_PKA_LIB_URL) $(BFSOC_PKA_COMMIT)
	git -C pka checkout -q FETCH_HEAD

	# Build the package
	KVER=$(KVERSION) WITH_DKMS=1 dpkg-buildpackage -rfakeroot -us -uc -b -j$(SONIC_CONFIG_MAKE_JOBS) --admindir $(SONIC_DPKG_ADMINDIR)
	
	mv ../$(MLXBF_PKA_DRIVER_DKMS) $(DEST)

	popd
