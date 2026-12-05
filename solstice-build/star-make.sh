#!/bin/sh
# make(1) wrapper that compiles the Star libraries (rsys, star-3d, star-sp,
# ssol, sanim, solstice, ...) with CPU_FLAGS instead of their default -O2.
#
#   CPU_FLAGS  optimisation and target flags, e.g. "-O3 -march=x86-64-v3"
#   USE_LTO    1 to add link-time optimisation, 0 (default) otherwise
#
# Every Star library's config.mk defines
#   CFLAGS_RELEASE   = -O2 -DNDEBUG $(CFLAGS_COMMON)
#   CXXFLAGS_RELEASE = -O2 -DNDEBUG $(CXXFLAGS_COMMON)   (star-sp, star-cpr)
#   LDFLAGS_RELEASE  = -s $(LDFLAGS_HARDENED)
# Star-Build fetches each library with "git reset --hard", so patching those
# files would be undone. Variables given on the make command line are instead
# passed to every sub-make through MAKEFLAGS and override the config.mk values;
# $(CFLAGS_COMMON) etc. stay unexpanded and resolve in each library, so the
# warnings and hardening flags of each project are kept. The CMake builds
# (oneTBB, Embree, Clipper2) do not read these variables.
#
# -frecord-gcc-switches stores the compiler options in .GCC.command.line of
# each object, which verify-flags.sh checks after installation.
set -eu

: "${CPU_FLAGS:=-O3 -march=x86-64-v3}"
: "${USE_LTO:=0}"

copt="${CPU_FLAGS} -frecord-gcc-switches"
lopt="${CPU_FLAGS} -frecord-gcc-switches"
case "${USE_LTO}" in
    0) ;;
    # Fat objects keep regular code next to the LTO bytecode, so the relocatable
    # links ("ld -r") of the static builds and the test programs still work.
    1) copt="${copt} -flto=auto -ffat-lto-objects"
       lopt="${lopt} -flto=auto" ;;
    *) echo "star-make.sh: USE_LTO must be 0 or 1, not '${USE_LTO}'" >&2
       exit 1 ;;
esac

exec make \
    "CFLAGS_RELEASE=${copt} -DNDEBUG \$(CFLAGS_COMMON)" \
    "CXXFLAGS_RELEASE=${copt} -DNDEBUG \$(CXXFLAGS_COMMON)" \
    "LDFLAGS_RELEASE=-s \$(LDFLAGS_HARDENED) ${lopt}" \
    "$@"
