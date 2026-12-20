# Native linux/arm64 Solstice (Apple Silicon)

`Dockerfile-noble-arm64` builds Solstice 0.11 (jdpipe forks, same pinned commits
as `Dockerfile-noble`) in a **native linux/arm64** container: no Rosetta, no
`--platform linux/amd64`, and no x86-64 binary. Embree 4.4.0 and oneTBB
2022.2.0-rc1 are compiled from source for AArch64.

```sh
# from the repository root
docker build --platform linux/arm64 -t solstice-noble-arm64 \
    -f solstice-build/Dockerfile-noble-arm64 solstice-build
docker run --rm solstice-noble-arm64 solstice --version
docker run --rm -v "$PWD:/host" solstice-noble-arm64 sh -c 'cp solstice-*.tar.gz /host/'
```

The resulting archive is named `solstice-0.11-aarch64-noble.tar.gz` and keeps the
layout of the other Dockerfiles (`tar --strip-components=1 -C /` for the image,
`--strip-components=3` for the existing installer).

## Build arguments

| ARG | Default | Purpose |
|-----|---------|---------|
| `JOBS` | `4` | parallel `make` jobs |
| `EMBREE_ISA` | `NEON2X` | `NEON2X` (8-wide BVH, "double-pumped" NEON) or `NEON` (4-wide BVH) |
| `CPU_FLAGS` | `-march=armv8.4-a+fp16+dotprod` | CPU targeting for Embree, oneTBB (clang) and the Star libraries (gcc) |
| `USE_LTO` | `0` | `1` adds `-flto=auto` to the Star libraries |

`CPU_FLAGS` is tested with **both gcc and clang** at the start of the build (a
program is compiled and run). A value rejected by either compiler, or one
containing `native`, stops the build. The default is the common baseline of the
M1 to M4 chips (ARMv8.4-A + FP16 + dot product), so the image runs on every
Apple Silicon Mac. `-mcpu=apple-m1` is **not** usable: GCC 13 (Ubuntu 24.04)
does not know it (`unknown value 'apple-m1' for '-mcpu'`), although clang 18
accepts it.

## Optimisation choices

* **Embree in NEON2X, built with clang.** On Linux aarch64, Embree 4.4.0 offers
  `EMBREE_MAX_ISA=NEON|NEON2X`. NEON2X compiles the "AVX2" target emulated on
  pairs of NEON registers (BVH8, 8 boxes per node). With
  `EMBREE_MAX_ISA=NEON2X`, Embree 4.4.0 compiles **only** this target
  (`EMBREE_LOWEST_ISA` + `EMBREE_TARGET_AVX2`), with no NEON fallback; this is
  harmless since every AArch64 chip has NEON. NEON gives a BVH4.
  **GCC 13 and clang 18 both accept NEON2X** on Linux aarch64 (full build,
  no error). clang builds Embree and oneTBB because it is the compiler Intel
  tests the ARM variant with (Apple Clang) and it understands `-mcpu=apple-*`.
  Embree already builds at `-O3`; `EMBREE_IGNORE_CMAKE_CXX_FLAGS=OFF` is needed
  so that its CMake does not discard `CPU_FLAGS`.
* **Star libraries built with gcc** (rsys, star-3d, star-sp, star-sf, ssol,
  sanim, solstice, …): gcc remains Solstice's compiler so that OpenMP uses
  **libgomp**. Their `CFLAGS_RELEASE` goes from `-O2` to `-O3 $(CPU_FLAGS)`.
  `BUILD_TYPE=RELEASE` is kept.
* **Verification**: everything is compiled with `-frecord-gcc-switches` (gcc) /
  `-frecord-command-line` (clang). The Dockerfile's `configure-arm64.sh verify`
  step:
  - reads `readelf -p .GCC.command.line` from `libembree4`, `libtbb`, `libs3d`,
    `libssol` and `solstice`;
  - checks them with `file`/`ldd`;
  - rejects any x86 ELF under `/usr/local`;
  - queries Embree (`rtcNewDevice("verbose=1")`) to confirm that the 8-wide
    target is compiled in.
* **LTO**: see the measurements below. Since each Star library is a separate
  `.so`, LTO only optimises within a library (no ssol → star-3d → Embree
  inlining).

## Patches applied (`configure-arm64.sh`)

No existing Dockerfile nor `configure-forks.sh` is modified. Every `sed` is
preceded by a check that its target occurs exactly once and followed by a check
of the result; a missing target fails the build.

| File | Patch | Why |
|------|-------|-----|
| Star-Build `config.mk` | `EMBREE_BINDIST = 1` → `0` | otherwise Star-Build downloads `embree_4.4.0_gnu_linux64.tgz` (x86-64) |
| `src/sci-libs/embree4.mk.in` | `-DEMBREE_MAX_ISA=AVX` → `${EMBREE_ISA}`, + `EMBREE_IGNORE_CMAKE_CXX_FLAGS=OFF`, `CMAKE_{C,CXX}_COMPILER=clang{,++}`, `CMAKE_{C,CXX}_FLAGS=${CPU_FLAGS}` | `AVX` is an x86 ISA; CPU targeting and compiler |
| `src/sys-libs/tbb.mk.in` | + `CMAKE_{C,CXX}_COMPILER=clang{,++}`, `CMAKE_{C,CXX}_FLAGS=${CPU_FLAGS}` | same toolchain and targeting as Embree |
| `src/misc/git.mk.in` | call `configure-arm64.sh star-lib` in `build_<lib>`, after Star-Build's `git reset --hard` | single injection point for each Star library's `config.mk` |
| each Star library's `config.mk` (13) | `-fcf-protection=full` → `-mbranch-protection=standard` | **required**: this x86 option (CET) is rejected on aarch64 by gcc (`not supported for this target`) and clang; the AArch64 equivalent is PAC + BTI |
| same | `CFLAGS_RELEASE = -O2` → `-O3 ${CPU_FLAGS} -frecord-gcc-switches` | performance + audit |
| star-sp, star-cpr | `CXXFLAGS_RELEASE = -O2` → `-O3 ${CPU_FLAGS} -frecord-gcc-switches` | same for their C++ code (Random123 generators, Clipper) |
| star-sp | `AES_CFLAGS = -DWITH_R123_AES -maes` → `AES_CFLAGS =` | **required**: `-maes` (AES-NI) is x86 (`c++: error: unrecognized command-line option '-maes'`). star-sp's `config.mk` documents this way of disabling it; Solstice and ssol use the Threefry generator (`SSP_RNG_THREEFRY`), not AES |
| all | reject any remaining x86 option (`-maes`, `-msse*`, `-mavx*`, `-mfma`, `-fcf-protection`…) | safeguard |
| same, if `USE_LTO=1` | `-flto=auto -ffat-lto-objects` (C and C++ compilation) and `-flto=auto -O3 ${CPU_FLAGS}` (link, except solstice-pp, which has no `LDFLAGS`) | LTO evaluation; "fat" objects for the `ld -r` / `objcopy --localize-hidden` steps of solstice's internal archives |

`CFLAGS` environment variables are not enough: the Star `config.mk` files set
`CFLAGS` unconditionally, and Star-Build only forwards `BUILD_TYPE`, `LIB_TYPE`
and `PREFIX`.

## Measurements

> **Important limitation.** These measurements were **not** taken on an Apple
> Silicon Mac. The only environment available was a 4-vCPU x86-64 Linux VM,
> where the arm64 image runs under qemu emulation (TCG). The absolute times
> bear no relation to an M1–M4 chip, and emulation smooths out SIMD
> differences: they only show that each variant works and gives the same
> result. Real measurements can be taken with the script below on the Mac, or
> with the `docker-arm64.yml` workflow on a GitHub ARM runner.

`solstice -t 4 -D 0,75 -n 1000000 -R yaml/test01_receiver.yaml yaml/test01.yaml`
(in `cache/solstice/*`), 3 runs, median:

| Variant | Environment | Runs (s) | Median (s) | Result (cos, first global line) |
|---------|-------------|----------|------------|---------------------------------|
| `EMBREE_ISA=NEON2X`, `USE_LTO=0` (default) | arm64 under qemu, 4 vCPU | 40.41 / 41.21 / 43.27 | **41.21** | 0.965926 ± 2.52995e-09 |
| `EMBREE_ISA=NEON`, `USE_LTO=0` | arm64 under qemu, 4 vCPU | 41.58 / 41.65 / 44.26 | 41.65 | 0.965926 ± 2.52995e-09 |
| `EMBREE_ISA=NEON2X`, `USE_LTO=1` | arm64 under qemu, 4 vCPU | 40.26 / 40.94 / 41.02 | 40.94 | 0.965926 ± 2.52995e-09 |
| original amd64 image under emulation | — | not measured | — | see below |
| **native** amd64 reference on the same host (Embree AVX built from source) | native x86-64, 4 vCPU | 1.01 / 1.03 / 1.12 | 1.03 | 0.965926 ± 2.52995e-09 |

* NEON2X and NEON tie under qemu (−1%, within noise). This is expected:
  - qemu does not reproduce real SIMD throughput;
  - `test01` holds only one reflector and one receiver (a few triangles), so
    BVH width barely matters there.

  The NEON2X (BVH8) gain should show on large heliostat fields and on real
  hardware. NEON2X stays the default: it is Embree's default choice on Apple
  Silicon and no regression was measured.
* LTO: −0.7%, within noise, with no change in results or tests. Not
  "measurably faster", hence **`USE_LTO=0` by default**.
* The original amd64 image could not be built here: Star-Build downloads
  `embree_4.4.0_gnu_linux64.tgz` from `www.meso-star.com`, which the test
  environment's network policy blocks. On a Mac, compare with
  `docker build --platform linux/amd64 -f solstice-build/Dockerfile-noble …`
  and the same script.
* The native amd64 row only quantifies the cost of qemu emulation (about 40×)
  on this host; it says nothing about a Mac.
* All four configurations give bit-identical results on this scene.

### Tests (ssol, sanim, solstice)

The original Dockerfile's tests are all kept and blocking. They run with
`OMP_NUM_THREADS=2` as in `Dockerfile-noble`, and also under
`taskset` on the first two usable CPUs (the same block as
`Dockerfile-noble-avx2`). ssol sizes its thread pool with `omp_get_num_procs()`,
which follows the CPU affinity and **ignores `OMP_NUM_THREADS`**. Without
`taskset`, the tests therefore use every CPU of the build machine.

| Suite | arm64, 2 CPUs | amd64, 2 CPUs | arm64, 4 CPUs | amd64, 4 CPUs |
|-------|---------------|---------------|---------------|---------------|
| ssol (29 tests) | pass | pass | **`test_ssol_solver3` fails** | pass |
| sanim | pass | pass | pass | pass |
| solstice (41 tests) | pass | pass | **`simulation_time_test01..05` fail** | **same 5 failures** |

(arm64 emulated with qemu, amd64 native, same sources and pinned commits.)

Why more CPUs break these tests:

* The Monte Carlo samples are split between threads, each with its own random
  stream. Changing the number of threads changes the samples, and so the
  estimate, while keeping it statistically valid.
* `test_ssol_solver3` checks the estimated standard error against a reference
  with an absolute tolerance of 10 (`eq_eps(SE, std, 10)`), the reference being
  2828 ± 199. On arm64:

  | CPUs | Result |
  |------|--------|
  | 1 | 2786 ± 197.51 (pass) |
  | 2 | 2786 ± 197.51 (pass) |
  | 3 | 2644.58 ± 192.49 (fail) |
  | 4 | 2531.44 ± 188.36 (fail) |

  The standard deviation of the standard error at N = 20,000 is about 7, so a
  tolerance of 10 lets a fair share of valid sample splits fail.
* `test_solstice_simulation_time_test01..05` compares a run with
  `-L lat,lon -T date` against one with `-D az,el`. Their standard error is
  only rounding residue (about 1e-9, or exactly 0 depending on how the samples
  are split), so the 2σ intervals stop overlapping with four or more CPUs,
  whatever the compiler flags or Embree build.

**arm64 and amd64 do not give identical numbers.** The Threefry stream, star-sp
sampling and libm functions are bit-identical on both platforms (checked with a
probe program), but for the same seed and CPU count the two platforms end up
with different samples (for example 179 hits on the `test_ssol_solver3` target
on arm64 vs 201 on amd64, for 200 ± 14 expected). The divergence comes from a
floating-point computation upstream of the generator. Likely, not proven: the
approximate reciprocals in Embree's intersectors (`rcpps` on x86, `FRECPE` on
NEON), or Clipper2. A one-ulp difference on one ray shifts the consumption of
random numbers, and so the whole sample. Results are **statistically
equivalent, not bit-identical**, between architectures, and between runs with
different CPU counts on the same architecture. Compare them with their
standard errors, not digit by digit.

### Not applied: `long double` in star-sp

`ssp_rng_canonical()` (star-sp) multiplies by a `long double` on every draw
(`tmp*rng->r`). On aarch64, `long double` is 128 bits wide and **emulated in
software** (`__multf3`), unlike the 80-bit x87 type on x86. The result is
exact (multiplication by 2^64); only the cost differs. A source patch (`double`
instead of `long double`) could speed up every random draw. It is not applied,
because it could not be measured on real hardware and because it would patch
source code rather than configuration.

## CPU check at start-up

The runtime image starts through `arm64-entrypoint.sh`. With the default
`CPU_FLAGS`, it reads the `Features` line of `/proc/cpuinfo` and refuses to run (exit code 132, with a
message) on a CPU lacking what the default `CPU_FLAGS` uses: `fphp`,
`asimdhp`, `asimddp`, `atomics`, `asimdrdm`, `jscvt`, `fcma`, `lrcpc`,
`ilrcpc` and `flagm`. Without it, such a CPU would stop on "Illegal
instruction" at some point during a run.

* Supported: Apple M1 and later, AWS Graviton3/4, Arm Neoverse V1/V2/N2
  (including GitHub `ubuntu-24.04-arm` runners).
* Not supported by the default build: Neoverse N1 (AWS Graviton2, Ampere Altra),
  Cortex-A76 (Raspberry Pi 5) and older. Rebuild with
  `--build-arg CPU_FLAGS="-march=armv8.2-a+fp16+dotprod"` for them.
* An image built with other `CPU_FLAGS` has no feature list and starts
  without the check.
* `SOLSTICE_SKIP_CPU_CHECK=1` bypasses the check, e.g. to copy the archive out
  of the image on an unsupported machine.

## Recommended Docker Desktop settings (Mac)

* **Resources → CPUs**: all performance cores, or even all cores (Solstice is
  parallelised with OpenMP and scales very well).
* **Resources → Memory**: 4 GB is enough for `test01`. Plan 8 GB or more for
  large scenes, and for `JOBS` > 4 during the build (clang uses about 1 GB per
  job on Embree).
* **General → Virtual Machine Options**: *Apple Virtualization framework* (or
  Docker VMM on recent versions). Turning off "Use Rosetta for x86_64/amd64
  emulation" has no effect on this image (everything is arm64). Do check that
  the image really is arm64:
  `docker image inspect -f '{{.Architecture}}' solstice-noble-arm64` → `arm64`.
* **Output files**: avoid *bind mounts* (`-v "$PWD:/work"`) for large files
  produced by Solstice (path dumps, VTK, large `-n` outputs). macOS ↔ VM file
  sharing (VirtioFS) is much slower than the VM's disk. Write to a named volume
  or inside the container, then copy the final result:

  ```sh
  docker volume create solstice-out
  docker run --rm -v solstice-out:/work -w /work solstice-noble-arm64 \
      sh -c 'solstice -t 8 ... -o result.txt scene.yaml'
  docker run --rm -v solstice-out:/work -v "$PWD:/host" solstice-noble-arm64 cp /work/result.txt /host/
  ```

## OpenMP on chips with performance and efficiency cores

Solstice (`-t N`) starts `N` OpenMP threads (libgomp), and Embree/oneTBB are
called from these threads.

* `-t` and `OMP_NUM_THREADS`: use **the number of CPUs allocated to Docker**
  (`docker run --rm solstice-noble-arm64 nproc`).
  - In the Linux VM, P and E cores show up as undifferentiated vCPUs; macOS
    schedules the vCPUs onto the physical cores.
  - On a "base" M1/M2/M3 (4P+4E): `-t 8` if 8 CPUs are allocated. If Docker
    only has 4 CPUs, use `-t 4` (macOS will favour the P cores for them).
  - Do not exceed the number of vCPUs.
* `OMP_PROC_BIND=false` (libgomp's default): **do not pin** threads.
  - Pinning (`OMP_PROC_BIND=true/close/spread`) fixes one thread per vCPU, but
    the VM does not know which vCPU is running on an E core at any moment, so
    threads pinned to slow vCPUs become stragglers.
  - Solstice distributes rays dynamically, so letting the scheduler migrate
    threads is the best choice.
* If the machine is used for other work during a run, reduce `-t` by 1 or 2
  rather than allocating fewer CPUs to Docker.

```sh
docker run --rm -e OMP_NUM_THREADS=8 -e OMP_PROC_BIND=false \
    -v solstice-out:/work -w /work solstice-noble-arm64 solstice -t 8 ...
```

## Reproducing the benchmark

```sh
docker build --platform linux/arm64 --target build --build-arg EMBREE_ISA=NEON2X \
    -t solstice-arm64-build -f solstice-build/Dockerfile-noble-arm64 solstice-build
docker run --rm -e N="$(docker run --rm solstice-arm64-build nproc)" solstice-arm64-build sh -c '
  cd /build/star-build/cache/solstice/*
  for i in 1 2 3; do
    s=$(date +%s.%N)
    solstice -t "$N" -D 0,75 -n 1000000 -R yaml/test01_receiver.yaml yaml/test01.yaml > /dev/null
    e=$(date +%s.%N); awk "BEGIN { printf \"%.2f\n\", $e - $s }"
  done | sort -n | sed -n 2p'
```

The manual workflow `.github/workflows/docker-arm64.yml` does the same on a
GitHub `ubuntu-24.04-arm` runner (real Arm Neoverse hardware).
