SHELL = /bin/bash
.SHELLFLAGS += -e
.DELETE_ON_ERROR:

ifeq ($(BLDENV),bookworm)
PACKAGE = perl-modules-5.36_5.36.0-7+deb12u4+sonic1_all.deb
else ifeq ($(BLDENV),trixie)
PACKAGE = perl-modules-5.40_5.40.1-6+deb13u1+sonic1_all.deb
else
$(error Unsupported Perl package distribution: $(BLDENV))
endif

VERSIONS = $(wildcard ../../files/build/versions-public/dockers/docker-base-$(BLDENV)/versions-deb-$(BLDENV)*) \
           $(wildcard ../../files/build/versions-public/host-image/versions-deb-$(BLDENV)*)

$(DEST)/$(PACKAGE): rebuild.py packages.json archive-tar-size-limit.patch t/size-limit.t $(VERSIONS)
	test -n "$(VERSIONS)"
	python3 rebuild.py --suite $(BLDENV) $(addprefix --versions ,$(VERSIONS)) --output $@
