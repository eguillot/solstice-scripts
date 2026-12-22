#!/bin/sh
# Native linux/arm64 patches for the pinned Star-Build checkout and for the
# Star libraries it fetches. Used by Dockerfile-noble-arm64 only; the x86-64
# Dockerfiles and configure-forks.sh are left untouched.
#
# Every edit is guarded: the target text must be present exactly once before
# sed runs, and the result is checked afterwards, so an upstream change makes
# the build fail loudly instead of silently keeping x86-64 settings.
#
#   sh configure-arm64.sh check-flags      # CPU_FLAGS accepted by gcc and clang?
#   sh configure-arm64.sh star-build       # in the Star-Build checkout (CPU_FLAGS)
#   sh configure-arm64.sh embree           # in the Star-Build checkout (EMBREE_ISA, CPU_FLAGS)
#   sh configure-arm64.sh star-lib         # in a fetched Star library (CPU_FLAGS, USE_LTO)
#   sh configure-arm64.sh verify           # after the build (CPU_FLAGS, EMBREE_ISA)
#
# Inputs come from the environment (the Dockerfile ARGs).
set -eu

die() {
    printf 'configure-arm64: %s\n' "$*" >&2
    exit 1
}

# require_once FILE FIXED-STRING: the string must occur on exactly one line.
require_once() {
    n=$(grep -cF -- "$2" "$1" || true)
    [ "$n" -eq 1 ] || die "$1: expected exactly one line containing '$2', found $n"
}

need_cpu_flags() {
    [ -n "${CPU_FLAGS:-}" ] || die "CPU_FLAGS is empty"
    case " ${CPU_FLAGS} " in
        *" -march=native "*|*" -mcpu=native "*|*" -mtune=native "*)
            die "CPU_FLAGS must not use 'native': the image must run on every Apple M chip" ;;
        *[\|\#\&\\]*) die "CPU_FLAGS contains a character reserved by the sed edits" ;;
    esac
}

# Both compilers see CPU_FLAGS: clang builds Embree and oneTBB, gcc builds the
# Star libraries (OpenMP through libgomp). Reject the value up front if either
# refuses it, e.g. -mcpu=apple-m1, which GCC 13 does not know.
check_flags() {
    need_cpu_flags
    tmp=$(mktemp -d)
    printf 'int main(void) { return 0; }\n' > "$tmp/t.c"
    for cc in gcc clang; do
        # shellcheck disable=SC2086
        $cc -Werror -O3 ${CPU_FLAGS} -mbranch-protection=standard \
            "$tmp/t.c" -o "$tmp/t" \
            || die "$cc rejects CPU_FLAGS='${CPU_FLAGS}'"
        "$tmp/t" || die "a binary built with CPU_FLAGS='${CPU_FLAGS}' does not run on this CPU"
    done
    rm -rf "$tmp"
    printf 'configure-arm64: gcc and clang accept CPU_FLAGS=%s\n' "${CPU_FLAGS}"
}

# Star-Build itself: build Embree/oneTBB from source, compile oneTBB with clang
# and CPU_FLAGS, and run the per-library hook after each Git fetch.
patch_star_build() {
    need_cpu_flags
    [ -f config.mk ] && [ -f src/misc/git.mk.in ] || die "run me in the Star-Build checkout"

    # 1. Never use the x86-64 Embree binary package.
    require_once config.mk 'EMBREE_BINDIST = 1'
    sed -i 's/^EMBREE_BINDIST = 1$/EMBREE_BINDIST = 0/' config.mk
    grep -qx 'EMBREE_BINDIST = 0' config.mk || die "config.mk: EMBREE_BINDIST not set to 0"

    # 2. oneTBB: same compiler and CPU tuning as Embree. CMake's Release
    #    configuration already adds -O3 -DNDEBUG.
    f=src/sys-libs/tbb.mk.in
    require_once "$f" ' -DTBB_TEST=OFF'
    sed -i "s| -DTBB_TEST=OFF$| -DTBB_TEST=OFF\\\\\\
 -DCMAKE_C_COMPILER=clang\\\\\\
 -DCMAKE_CXX_COMPILER=clang++\\\\\\
 -DCMAKE_C_FLAGS=\"${CPU_FLAGS} -frecord-command-line\"\\\\\\
 -DCMAKE_CXX_FLAGS=\"${CPU_FLAGS} -frecord-command-line\"|" "$f"
    require_once "$f" "-DCMAKE_CXX_FLAGS=\"${CPU_FLAGS} -frecord-command-line\""

    # 3. Hook: patch each Star library's config.mk right after Star-Build has
    #    fetched (git reset --hard) it and before it is compiled.
    f=src/misc/git.mk.in
    require_once "$f" '	rm -f $$(find src -name "*.d") &&\'
    sed -i 's|^\trm -f \$\$(find src -name "\*\.d") &&\\$|\tsh /build/configure-arm64.sh star-lib \&\&\\\n&|' "$f"
    require_once "$f" '	sh /build/configure-arm64.sh star-lib &&\'
}

# Embree 4: replace the x86-only EMBREE_MAX_ISA=AVX with NEON or NEON2X, build
# with clang and let CMAKE_*_FLAGS through (Embree discards them by default).
patch_embree() {
    need_cpu_flags
    case "${EMBREE_ISA:-}" in
        NEON|NEON2X) ;;
        *) die "EMBREE_ISA must be NEON or NEON2X, not '${EMBREE_ISA:-}'" ;;
    esac
    f=src/sci-libs/embree4.mk.in
    require_once "$f" ' -DEMBREE_MAX_ISA=AVX\'
    sed -i "s| -DEMBREE_MAX_ISA=AVX\\\\$| -DEMBREE_MAX_ISA=${EMBREE_ISA}\\\\\\
 -DEMBREE_IGNORE_CMAKE_CXX_FLAGS=OFF\\\\\\
 -DCMAKE_C_COMPILER=clang\\\\\\
 -DCMAKE_CXX_COMPILER=clang++\\\\\\
 -DCMAKE_C_FLAGS=\"${CPU_FLAGS} -frecord-command-line\"\\\\\\
 -DCMAKE_CXX_FLAGS=\"${CPU_FLAGS} -frecord-command-line\"\\\\|" "$f"
    require_once "$f" " -DEMBREE_MAX_ISA=${EMBREE_ISA}\\"
    require_once "$f" '-DEMBREE_IGNORE_CMAKE_CXX_FLAGS=OFF'
    if grep -q 'EMBREE_MAX_ISA=AVX' "$f"; then die "$f: x86 ISA still present"; fi
}

# One Star library (cwd = its checkout, called from the git.mk.in hook).
patch_star_lib() {
    need_cpu_flags
    f=config.mk
    [ -f "$f" ] || die "$(pwd): no config.mk"
    lib=$(basename "$(dirname "$(pwd)")")

    # Idempotent: Star-Build resets the checkout before each build, but the
    # hook may also run on an already patched tree.
    if grep -q '^# configure-arm64: patched' "$f"; then return 0; fi

    # x86-only CET hardening is rejected by gcc and clang on aarch64; use
    # the AArch64 equivalent (pointer authentication + BTI).
    require_once "$f" '-fcf-protection=full'
    sed -i 's|-fcf-protection=full|-mbranch-protection=standard|' "$f"

    # -O2 -> -O3, CPU tuning, and record the switches in the binaries so
    # that readelf -p .GCC.command.line can audit them.
    require_once "$f" 'CFLAGS_RELEASE = -O2 '
    sed -i "s|^CFLAGS_RELEASE = -O2 |CFLAGS_RELEASE = -O3 ${CPU_FLAGS} -frecord-gcc-switches |" "$f"
    require_once "$f" "CFLAGS_RELEASE = -O3 ${CPU_FLAGS} -frecord-gcc-switches "

    # Same for the C++ parts (star-sp's Random123 RNGs, star-cpr).
    has_cxx=0
    if grep -q '^CXXFLAGS_RELEASE' "$f"; then
        has_cxx=1
        require_once "$f" 'CXXFLAGS_RELEASE = -O2 '
        sed -i "s|^CXXFLAGS_RELEASE = -O2 |CXXFLAGS_RELEASE = -O3 ${CPU_FLAGS} -frecord-gcc-switches |" "$f"
        require_once "$f" "CXXFLAGS_RELEASE = -O3 ${CPU_FLAGS} -frecord-gcc-switches "
    fi

    # star-sp enables the Random123 AES-NI generator with -maes, an x86-only
    # instruction set. Its config.mk documents disabling it by emptying
    # AES_CFLAGS; Solstice and ssol use the Threefry generator.
    if grep -q -- '-maes' "$f"; then
        require_once "$f" 'AES_CFLAGS = -DWITH_R123_AES -maes'
        sed -i 's|^AES_CFLAGS = -DWITH_R123_AES -maes$|AES_CFLAGS =|' "$f"
        require_once "$f" 'AES_CFLAGS ='
    fi

    # Nothing x86-specific may be left.
    if grep -nE -- '-m(aes|sse|avx|fma|bmi|lzcnt|f16c|arch=x86|tune=x86)|-fcf-protection' "$f"; then
        die "$lib: x86-only compiler options left in $f"
    fi

    if [ "${USE_LTO:-0}" = 1 ]; then
        # Fat objects keep the ld -r / objcopy --localize-hidden steps used for
        # static archives working; the shared libraries and executables get
        # link-time optimisation within each library.
        sed -i "s|^CFLAGS_RELEASE = -O3 |CFLAGS_RELEASE = -flto=auto -ffat-lto-objects -O3 |" "$f"
        if [ "$has_cxx" = 1 ]; then
            sed -i "s|^CXXFLAGS_RELEASE = -O3 |CXXFLAGS_RELEASE = -flto=auto -ffat-lto-objects -O3 |" "$f"
        fi
        # solstice-pp has no LDFLAGS: it links with its CFLAGS.
        if grep -q '^LDFLAGS_RELEASE' "$f"; then
            require_once "$f" 'LDFLAGS_RELEASE = -s '
            sed -i "s|^LDFLAGS_RELEASE = -s |LDFLAGS_RELEASE = -s -flto=auto -O3 ${CPU_FLAGS} |" "$f"
            require_once "$f" "LDFLAGS_RELEASE = -s -flto=auto -O3 ${CPU_FLAGS} "
        fi
    fi

    printf '\n# configure-arm64: patched (CPU_FLAGS=%s USE_LTO=%s)\n' \
        "${CPU_FLAGS}" "${USE_LTO:-0}" >> "$f"
    printf 'configure-arm64: %s: -O3 %s, -mbranch-protection=standard, LTO=%s\n' \
        "$lib" "${CPU_FLAGS}" "${USE_LTO:-0}"
}

# Post-build audit (cwd = Star-Build checkout, PREFIX=/usr/local).
verify() {
    need_cpu_flags
    p=/usr/local
    embree=$p/lib/libembree4.so.4
    tbb=$p/lib/libtbb.so.12

    # No x86-64 package may have been downloaded or installed.
    if find cache -iname '*gnu_linux64*' | grep .; then
        die "an x86-64 binary package was fetched"
    fi
    # file -b prints the type alone, so a file name cannot match.
    x86=$(find "$p" -type f -exec sh -c '
        for f; do
            if file -b "$f" | grep -qE "x86-64|80386"; then echo "$f"; fi
        done' sh {} +)
    if [ -n "$x86" ]; then
        echo "$x86" >&2
        die "x86 binaries found under $p"
    fi

    for f in "$p/bin/solstice" "$embree" "$tbb" "$p/lib/libs3d.so" "$p/lib/libssol.so"; do
        file -L "$f" | grep -q 'ELF 64-bit LSB .*ARM aarch64' || die "$f is not an AArch64 ELF"
        file -L "$f"
    done
    ldd "$p/bin/solstice" | grep -q 'not found' && die "solstice has unresolved libraries"
    ldd "$p/bin/solstice" | grep -q 'libgomp' || die "solstice is not linked to libgomp"
    ldd "$embree" | grep -q "$tbb" || die "libembree4 does not use the oneTBB built here"

    # The recorded compiler switches must carry every CPU flag; Embree and
    # oneTBB must come from clang, the Star code from gcc at -O3.
    for f in "$embree" "$tbb" "$p/lib/libs3d.so" "$p/lib/libssol.so" "$p/bin/solstice"; do
        rec=$(readelf -p .GCC.command.line "$f" 2>/dev/null) || die "$f: no .GCC.command.line"
        for flag in ${CPU_FLAGS}; do
            printf '%s\n' "$rec" | grep -qF -- "$flag" || die "$f: '$flag' not applied"
        done
        case "$f" in
            "$embree"|"$tbb") printf '%s\n' "$rec" | grep -q 'clang' || die "$f: not built by clang" ;;
            *) printf '%s\n' "$rec" | grep -qE 'GNU (C|GIMPLE)' && printf '%s\n' "$rec" | grep -q -- ' -O3' \
                   || die "$f: not built by gcc -O3" ;;
        esac
        printf 'configure-arm64: %s: %s OK\n' "$f" "${CPU_FLAGS}"
    done

    # Embree reports the ISAs it was compiled for: NEON2X is the "AVX2"
    # (8-wide) target on AArch64.
    tmp=$(mktemp -d)
    printf '%s\n' '#include <embree4/rtcore.h>' \
        'int main(void) { RTCDevice d = rtcNewDevice("verbose=1");' \
        '  if (!d) return 1; rtcReleaseDevice(d); return 0; }' > "$tmp/isa.c"
    gcc "$tmp/isa.c" -I"$p/include" -L"$p/lib" -lembree4 -o "$tmp/isa"
    "$tmp/isa" > "$tmp/isa.txt"
    targets=$(grep 'compile time enabled' "$tmp/isa.txt") || die "no Embree target list"
    printf 'configure-arm64: Embree %s\n' "$targets"
    case "${EMBREE_ISA}" in
        NEON2X) printf '%s\n' "$targets" | grep -q 'AVX2' || die "Embree lacks the NEON2X target" ;;
        NEON) printf '%s\n' "$targets" | grep -q 'AVX2' && die "Embree unexpectedly has NEON2X" ;;
    esac
    rm -rf "$tmp"
}

case "${1:-}" in
    check-flags) check_flags ;;
    star-build) patch_star_build ;;
    embree) patch_embree ;;
    star-lib) patch_star_lib ;;
    verify) verify ;;
    *) die "usage: configure-arm64.sh check-flags|star-build|embree|star-lib|verify" ;;
esac
