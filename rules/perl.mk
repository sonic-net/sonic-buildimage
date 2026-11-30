# Keep the distribution Perl interpreter/ABI; backport into its pure modules package.
PERL_MODULES_TRIXIE = perl-modules-5.40_5.40.1-6+deb13u1+sonic1_all.deb
PERL_MODULES_BOOKWORM = perl-modules-5.36_5.36.0-7+deb12u4+sonic1_all.deb

ifeq ($(BLDENV),bookworm)
PERL_MODULES = $(PERL_MODULES_BOOKWORM)
else ifeq ($(BLDENV),trixie)
PERL_MODULES = $(PERL_MODULES_TRIXIE)
endif

ifneq ($(PERL_MODULES),)
$(PERL_MODULES)_SRC_PATH = $(SRC_PATH)/perl
SONIC_MAKE_DEBS += $(PERL_MODULES)
endif
