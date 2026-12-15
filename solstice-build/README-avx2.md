# Solstice for x86-64-v3 CPUs (AVX2 + FMA): `Dockerfile-noble-avx2`

This image builds the same Solstice as `Dockerfile-noble`: Ubuntu 24.04,
pinned commits, jdpipe forks, static LibYAML in `/opt/solstice-yaml`, the same
test suites and the same archive layout. Two things change:

1. **Embree 4.4.0 and oneTBB 2022.2.0-rc1 are compiled from source**
   (`EMBREE_BINDIST=0`) with `EMBREE_MAX_ISA=AVX2`. The image no longer
   downloads Meso-Star's precompiled Embree, whose ISA level is not guaranteed.
2. **The Star libraries and Solstice are compiled with
   `-O3 -march=x86-64-v3`**. x86-64-v3 is the Haswell level: AVX2, FMA,
   BMI1/2, F16C, MOVBE and LZCNT, which the i9-10900K supports as well. The
   same image runs on both machines. It uses neither AVX-512 nor
   `-march=native`.

Target machines: Intel i9-10900K (Comet Lake, 10 c / 20 t, Debian 13, bare
metal) and 2× Xeon E5-2620 v3 (Haswell-EP, 2 × 6 c / 12 t, 2 NUMA nodes, VM or
LXC under Proxmox VE 9).

## Build and run

```sh
# From the repository root
docker build --platform linux/amd64 -t solstice-noble-avx2 \
    -f solstice-build/Dockerfile-noble-avx2 solstice-build

docker run --rm solstice-noble-avx2 solstice --version
docker run --rm solstice-noble-avx2 embree-info | grep -A1 Targets   # Embree ISA selected
docker run --rm -e SOLSTICE_SKIP_CPU_CHECK=1 -v "$PWD:/host" \
    solstice-noble-avx2 sh -c 'cp solstice-*.tar.gz /host/'          # solstice-0.11-x86_64-noble-avx2.tar.gz
```

| ARG | Default | Purpose |
|---|---|---|
| `JOBS` | `4` | `make` parallelism |
| `EMBREE_ISA` | `AVX2` | Embree's `EMBREE_MAX_ISA`. Values accepted by Embree 4.4.0: `SSE2`, `SSE4.2`, `AVX`, `AVX2`, `AVX512` (checked in its `CMakeLists.txt`; `AVX512SKX` remains an alias, `NONE` and `DEFAULT` also exist). Embree also builds every lower ISA and picks the best one at run time. |
| `CPU_FLAGS` | `-O3 -march=x86-64-v3` | compiler flags of the Star libraries, Solstice and their tests |
| `USE_LTO` | `0` | `1` adds `-flto=auto -ffat-lto-objects` (no measured gain, see below) |

The archive keeps the `solstice-<ver>-<arch>-noble-avx2/usr/local/...` layout,
compatible with the existing installer (`--strip-components=3`).

### CPU check at start-up

The entry point (`avx2-entrypoint.sh`) reads `/proc/cpuinfo`. If `avx2`,
`fma`, `bmi1`, `bmi2`, `f16c`, `movbe` or `abm` is missing, it refuses to run
the command, exits with code 132 and prints a message instead of letting
Solstice crash on an illegal instruction:

```text
solstice-noble-avx2: this CPU lacks avx2 fma.
  ...
  AVX2 missing: check the Proxmox CPU type. In a Proxmox VE guest, set the
  VM's CPU type to "host" (or at least "x86-64-v3"); the default
  x86-64-v2-AES hides AVX2.
```

`SOLSTICE_SKIP_CPU_CHECK=1` disables the check, for instance to copy the
archive out of the image on an older machine.

### Example with OpenMP variables

```sh
docker run --rm -v "$PWD:/work" -w /work \
    -e OMP_PLACES=cores -e OMP_PROC_BIND=spread \
    solstice-noble-avx2 solstice -t 10 -D 0,75 -n 1000000 -R receiver.yaml plant.yaml

# Dual Xeon: NUMA interleaving. set_mempolicy() needs CAP_SYS_NICE under
# Docker's default seccomp profile (otherwise "Operation not permitted").
docker run --rm --cap-add SYS_NICE -v "$PWD:/work" -w /work \
    solstice-noble-avx2 numactl --interleave=all solstice -t 24 ...
```

## Patches applied and why

`Dockerfile-noble` and `configure-forks.sh` are unchanged.
`configure-forks.sh` is applied as is, then:

| # | File | Patch | Why |
|---|---|---|---|
| 1 | `configure-avx2.sh` → Star-Build's `config.mk` | `EMBREE_BINDIST = 1` → `0` | Compiles Embree 4.4.0 and oneTBB 2022.2.0-rc1 from source (recipes `src/sci-libs/embree_4.4.0.sh`, `embree4.mk.in`, `src/sys-libs/tbb.mk.in`) instead of downloading `embree_4.4.0_gnu_linux64.tgz`. |
| 2 | `configure-avx2.sh` → `src/sci-libs/embree4.mk.in` | `-DEMBREE_MAX_ISA=AVX` → `-DEMBREE_MAX_ISA=${EMBREE_ISA}` | Star-Build caps Embree at AVX. With AVX2, the SSE2, SSE4.2, AVX and AVX2 kernels are compiled, with run-time dispatch. |
| 3 | `star-make.sh` (no file patched) | `CFLAGS_RELEASE`, `CXXFLAGS_RELEASE` and `LDFLAGS_RELEASE` given on the `make` command line | The 13 Star projects of the chain (rsys, star-3d, star-3dut, star-sp, star-stl, polygon, star-cpr, star-sf, star-cem, ssol, sanim, solstice-pp, solstice) all define `CFLAGS_RELEASE = -O2 -DNDEBUG $(CFLAGS_COMMON)`. Patching their `config.mk` would not last: Star-Build runs `git reset --hard` in every `fetch_<lib>`. A variable given on the command line reaches every sub-`make` through `MAKEFLAGS` and overrides `config.mk`. `$(CFLAGS_COMMON)` stays unexpanded and resolves in each project, so warnings and hardening (`-fstack-protector-strong`, `-fcf-protection`, …) are kept. `BUILD_TYPE=RELEASE` is unchanged. |
| 4 | `star-make.sh` | `-frecord-gcc-switches` | Records the options of each compilation unit in `.GCC.command.line`. The section survives the `-s` of `LDFLAGS_RELEASE`. |
| 5 | Dockerfile, test step | `taskset -c <2 CPUs>` on the ssol and Solstice tests | See "CPU-count-sensitive test" below. No test is removed or disabled. |

Every `sed` in `configure-avx2.sh` first checks that its target occurs
**exactly once** (`grep -c`), then checks the resulting value. An
`EMBREE_ISA` value outside the list also stops the build.

### Proofs in the build

- **Flags applied**: `verify-flags.sh /usr/local` reads `.GCC.command.line`
  of every installed `.so` and executable. Embree, oneTBB and Clipper2 are
  excluded: they are CMake projects with their own flags. The build fails if
  a compilation unit lacks any of the `CPU_FLAGS`, or if a hot-path library
  is missing. Excerpt:

  ```text
  verify-flags: libs3d.so                  1 distinct command lines, all with: -O3 -march=x86-64-v3
  verify-flags: libssol.so                 1 distinct command lines, all with: -O3 -march=x86-64-v3
  verify-flags: solstice                   2 distinct command lines, all with: -O3 -march=x86-64-v3
  verify-flags: OK
  $ readelf -p .GCC.command.line /usr/local/lib/libs3d.so
    [     0]  GNU C99 13.3.0 -march=x86-64-v3 -O3 -std=c99 -fvisibility=hidden -fstrict-aliasing -fcf-protection=full -fstack-protector-strong -fPIC -fasynchronous-unwind-tables -fstack-protector-strong -fstack-clash-protection
  ```

  With `USE_LTO=1`, the script also requires a `GNU GIMPLE` unit (code
  generated at link time).
- **Embree**: `EMBREE_MAX_ISA:STRING=AVX2` in `CMakeCache.txt`, presence of
  `libembree_avx2.a`, and `embree-info` prints
  `SSE2 SSE4.2 AVX AVX2 (compile time enabled)`.
- **ldd**: the build fails unless `libembree4.so.4` and `libtbb.so.12` come
  from `/usr/local/lib`, for both `solstice` and `libs3d.so`, in the build
  stage as well as in the final image:

  ```text
  libembree4.so.4 => /usr/local/lib/libembree4.so.4
  libtbb.so.12 => /usr/local/lib/libtbb.so.12
  ```

### CPU-count-sensitive test (pre-existing, unrelated to AVX2)

`test_solstice_simulation_time_test01` to `test05` failed (SIGABRT) in this
build on a 4-CPU machine. They also failed with `CPU_FLAGS=-O2` (the original
flags), with an `AVX` Embree and with an `SSE2` Embree, so the optimisation
flags are not the cause. Analysis:

- The test compares a `-T date -L location` run with a `-D` run whose angles
  are printed with `%g` (6 digits). The ±2σ intervals of the two runs must
  overlap.
- On these scenes the estimate is almost deterministic and σ is only rounding
  residue: 0, or about 1e-9, depending on how the samples are split between
  threads. The test only passes if one of the two σ is exactly 0, in which
  case its tolerance becomes E/1000.
- ssol sizes its thread pool with `omp_get_num_procs()`, which follows the
  CPU affinity and ignores `OMP_NUM_THREADS=2`. Measured on test01:
  `-t 1/2/3` pass, `-t 4` fails.

Fix chosen, without touching the tests: run the ssol and Solstice tests under
`taskset` on 2 CPUs, which gives the "2 threads" `Dockerfile-noble` already
asks for with `OMP_NUM_THREADS=2`. The 75 tests (ssol, sanim, Solstice) then
pass with `-O3 -march=x86-64-v3`, FMA included. `Dockerfile-noble` probably
has the same problem on a host with 4 or more CPUs, such as a GitHub runner.
The real fix belongs in the solstice fork: a relative tolerance in
`check_estimate`, or angles printed with `%.17g`. It is not done here because
the commits are pinned.

## Measurements

### What was measured, and where

The two target machines were not available. The figures below come from the
cloud VM used for development: **4 vCPUs "Intel Xeon @ 2.30GHz"**, no SMT,
1 NUMA node, AVX-512 present but not used, shared and therefore noisy.
**They do not replace measurements on the i9 and the dual Xeon:** `bench.sh`
is provided for that.

**The original `noble` image could not be built here**: the host
`www.meso-star.com`, from which Star-Build downloads the precompiled Embree,
is refused by this environment's network policy. The baseline is therefore
`solstice-ref-avx-o2`: this same Dockerfile with `EMBREE_ISA=AVX` and
`CPU_FLAGS=-O2`, i.e. Dockerfile-noble's flags and Star-Build's AVX cap, but
with a locally compiled Embree. The difference with Meso-Star's binary
remains to be measured on your machines (`bench.sh solstice-noble ...`).

Images compared:

| image | Embree | Star libraries |
|---|---|---|
| `solstice-ref-avx-o2` | source, max AVX | `-O2` (original flags) |
| `solstice-avx2embree-o2` | source, max AVX2 | `-O2` |
| `solstice-noble-avx2` (default) | source, max AVX2 | `-O3 -march=x86-64-v3` |
| `solstice-noble-avx2-lto` | source, max AVX2 | `-O3 -march=x86-64-v3 -flto=auto` |

### Single thread: effect of the compiler flags

Measured with 1 thread, which is little affected by neighbours on the VM.
Median of 7 runs, wall time of the `solstice` process in seconds (min–max in
parentheses).

| scene, 1 M samples, `-t 1` | ref AVX / -O2 | Embree AVX2 / -O2 | **AVX2 / -O3 v3** | AVX2 / -O3 v3 + LTO |
|---|---:|---:|---:|---:|
| `test01` (requested command) | 2.189 (2.14–2.31) | 2.184 (2.12–2.27) | **1.743 (1.72–1.79)** | 1.780 (1.73–1.83) |
| speed-up vs ref | 1.00 | 1.00 | **1.26** | 1.23 |
| 522-heliostat field (`bench-field.py`) | 5.142 (5.00–5.50) | 5.073 (4.94–5.25) | **4.482 (4.44–4.55)** | 4.525 (4.36–4.64) |
| speed-up vs ref | 1.00 | 1.01 | **1.15** | 1.14 |

### Requested command, 4 threads (3 runs, median)

`solstice -t 4 -D 0,75 -n 1000000 -R yaml/test01_receiver.yaml yaml/test01.yaml`

| image | default (s) | `OMP_PROC_BIND=spread OMP_PLACES=cores` (s) |
|---|---:|---:|
| ref AVX / -O2 | 0.751 (0.72–0.85) | 0.859 (0.77–0.87) |
| AVX2 / -O3 v3 | 0.777 (0.69–1.06) | 0.728 (0.72–0.84) |
| AVX2 / -O3 v3 + LTO | 0.770 (0.69–0.83) | 0.767 (0.70–0.86) |

At 4 threads on this VM, the spread (±15 %) exceeds the differences. test01
runs in under a second, so the time is dominated by scene loading and thread
start-up. The 522-heliostat field at 4 M samples leads to the same
conclusion (8.2 to 9.2 s, no significant difference). On a shared 4-vCPU VM,
OpenMP placement brings nothing measurable, which is expected without SMT or
NUMA.

### Conclusions

- **The gain comes from `-O3 -march=x86-64-v3` on the Star libraries**
  (+15 to +26 % single-threaded). Sums, dot products and random draws in
  ssol, star-sp and star-3d are vectorised with AVX2/FMA.
- **Embree AVX → AVX2 brings nothing measurable** on these scenes (+0 to
  +1 %). With flat heliostats and a shallow BVH, Embree's traversal does not
  dominate the time. `EMBREE_ISA=AVX2` is kept anyway: it is not slower, it is
  the right level for Haswell, and it helps on heavier meshed (STL) geometry.
- **LTO: no gain** (−3 to −1 %, within noise). The tests pass with LTO, but
  the hot path crosses shared-library boundaries (ssol → s3d → embree) that
  LTO cannot cross. **`USE_LTO=0` by default.**
- **Numerical results are statistically equivalent, not bit-identical.**
  Comparing the Solstice outputs at their printed precision (6 significant
  digits):
  - on test01, all four images give identical output;
  - on the 522-heliostat field, `-O2`, `-O3 -march=x86-64-v3` and LTO give
    identical output for the same Embree build, so the compiler flags of the
    Star libraries, FMA contraction included, do not change the printed
    results;
  - the AVX Embree (baseline) and the AVX2 Embree differ by about 0.1 σ:
    the two kernels compute intersections with different rounding, which
    changes a few paths.

  `-ffp-contract=off` therefore would not bring the results closer to
  `solstice-noble`; the Embree ISA would (`EMBREE_ISA=AVX`), but even then the
  Embree binary differs from Meso-Star's. To reproduce a run exactly, keep the
  same image, the same `-t` and the same `-G istate` file.

### To measure on your machines

```sh
# Images: build the three variants
docker build -t solstice-noble          -f solstice-build/Dockerfile-noble      solstice-build
docker build -t solstice-noble-avx2     -f solstice-build/Dockerfile-noble-avx2 solstice-build
docker build -t solstice-noble-avx2-lto --build-arg USE_LTO=1 \
             -f solstice-build/Dockerfile-noble-avx2 solstice-build

# i9-10900K: 10 vs 20 threads, default vs OMP_PROC_BIND/OMP_PLACES
solstice-build/bench.sh solstice-noble solstice-noble-avx2 solstice-noble-avx2-lto

# Dual Xeon: 12 vs 24 threads; default, bind, interleave, bind+interleave
# (added automatically when lscpu reports 2 NUMA nodes)
solstice-build/bench.sh solstice-noble solstice-noble-avx2 solstice-noble-avx2-lto

# More representative scene (optional)
python3 solstice-build/bench-field.py /tmp/field
solstice-build/bench.sh -n 4000000 -y /tmp/field/field.yaml solstice-noble solstice-noble-avx2
```

`bench.sh` writes `results.csv`, `summary.md` (the Markdown table to paste
here) and the Solstice output of each case. Images alternate within each
repetition, and the time is measured inside the container, excluding Docker
start-up.

| machine | image | threads | setting | median (s) | speed-up |
|---|---|---:|---|---:|---:|
| i9-10900K | noble / avx2 / avx2-lto | 10, 20 | default, bind | *to measure* | |
| 2× E5-2620 v3 | noble / avx2 / avx2-lto | 12, 24 | default, bind, interleave, bind+interleave | *to measure* | |

## Proxmox VE 9

### VM

The default CPU type, **`x86-64-v2-AES`, does not expose AVX2**: the image
then stops with "AVX2 missing: check the Proxmox CPU type".

```sh
# CPU type: "host" (the Xeon's full instruction set, no live migration to
# another CPU model) or at least "x86-64-v3".
qm set <vmid> --cpu host

# Same topology as the host, NUMA enabled, every thread allocated
# (2 sockets × 12 vCPUs = 24 hardware threads; cores 6 = physical cores only)
qm set <vmid> --sockets 2 --cores 12 --numa 1

# Optional: bind each virtual NUMA node to the matching physical node
qm set <vmid> --numa0 cpus=0-11,hostnodes=0,memory=16384,policy=bind \
              --numa1 cpus=12-23,hostnodes=1,memory=16384,policy=bind
```

In the web interface: *Hardware → Processors → Type = host*, *Sockets = 2*,
*Cores = 12*, *Enable NUMA* checked. Shut the VM down and start it again: a
reboot from inside the guest does not reload the CPU type.

### LXC (alternative without a virtualisation layer)

An LXC container shares the host kernel: it sees the Xeon's flags directly
(there is no "CPU type" to set) and the real NUMA topology, with no
virtualisation overhead. To run Docker inside it, enable
`features: nesting=1,keyctl=1` in `/etc/pve/lxc/<ctid>.conf` (*Options →
Features*). Do not limit `cores:`, or set it to 24. For `numactl`, still add
`--cap-add SYS_NICE` to `docker run`. Depending on the container's AppArmor
profile, `set_mempolicy` may still be refused: test with
`docker run --rm --cap-add SYS_NICE solstice-noble-avx2 numactl --interleave=all true`.

### Checking AVX2 in the guest

```sh
grep -o -w -E 'avx2|fma|bmi2|movbe' /proc/cpuinfo | sort -u   # must list all 4
lscpu | grep -E 'Model name|Socket|NUMA node'                  # 2 NUMA nodes expected on the dual Xeon
docker run --rm solstice-noble-avx2 embree-info | grep -A1 'Targets'
docker run --rm solstice-noble-avx2 solstice --version         # clear message if AVX2 is missing
```

## Recommended OpenMP settings

These are starting points, to be confirmed with `bench.sh`: no SMT or NUMA
measurement was possible here.

| machine | starting point | rationale |
|---|---|---|
| i9-10900K (1 socket, SMT) | `-t 20`, no OMP variable; compare with `-t 10` + `OMP_PROC_BIND=spread OMP_PLACES=cores` | Monte-Carlo ray tracing is bound by memory latency and branches, and usually benefits from SMT. On a single socket, placement changes little. |
| 2× E5-2620 v3 (2 NUMA nodes) | `-t 24`, `OMP_PROC_BIND=spread OMP_PLACES=cores`, `numactl --interleave=all` (with `--cap-add SYS_NICE`); compare with `-t 12` | `spread` distributes the threads over both sockets. The BVH and the scene are built by the main thread: with first-touch allocation all their memory lands on node 0, and interleaving spreads these read-shared pages over both memory controllers. |

The result depends on the thread count (`-t`), because the random
sub-streams are assigned per thread. To reproduce a computation, keep the
same `-t` (and the same RNG state, see below).

## Two machines in parallel, then merging the results

Solstice has **no seed option**. It has `-G istate=FILE:ostate=FILE`, which
reads and writes the state of its Threefry-4×64 generator (Random123,
counter-based). The file holds 4 counter words, 4 key words, then the
position in the block. The default initial state is `0 0 0 0 0 0 0 0 0`. Two
different keys give **two independent streams**, which is what counter-based
generators are designed for. Checked here: `istate=0 0 0 0 0 …` reproduces
the default run exactly, key 1 gives a different and reproducible stream, and
`ostate` keeps the key (the counter advances).

```sh
printf '0 0 0 0 0 0 0 0 0\n' > key0.rng      # = default seed
printf '0 0 0 0 1 0 0 0 0\n' > key1.rng      # independent stream

# i9-10900K
docker run --rm -v "$PWD:/w" -w /w solstice-noble-avx2 \
    solstice -t 20 -D 0,75 -n 3000000 -G istate=key0.rng -o A.out -R rcv.yaml plant.yaml
# Dual Xeon, at the same time
docker run --rm --cap-add SYS_NICE -v "$PWD:/w" -w /w solstice-noble-avx2 \
    numactl --interleave=all \
    solstice -t 24 -D 0,75 -n 2000000 -G istate=key1.rng -o B.out -R rcv.yaml plant.yaml

# Merge (Python 3, standard library only)
python3 solstice-build/merge-mc.py A.out B.out > merged.out
```

Split `-n` according to the relative speed of the two machines, measured with
`bench.sh`, so that they finish together. For a later computation, use other
keys (2, 3, …) or start again from each machine's `ostate`.

`merge-mc.py` follows the `solstice-output(5)` grammar. Every value is an
"E SE" estimate over the N experiments of its run. For independent runs:

    E  = Σ Nᵢ·Eᵢ / Σ Nᵢ
    SE = √(Σ Nᵢ²·SEᵢ²) / Σ Nᵢ

The script merges the global results, receivers, primaries (weighted by their
own sample counts), receiver×primary pairs and per-cell VTK maps
(`per_primitive`). It checks that the inputs describe the same scene and the
same sun directions. Efficiencies, which are ratios, are merged with the same
weighted mean: exact when the N are equal, to first order otherwise.
Validation on the 522-heliostat field: two 200,000-sample runs (keys 0 and 1)
merged and compared with one 400,000-sample run. The median SE ratio is 1.000
over 3,582 estimates, and the absorbed-flux difference is 0.16 σ.

## Limitations

- Measurements were taken on a 4-vCPU cloud VM, not on the i9 or the dual
  Xeon. SMT, NUMA and `numactl` could only be checked functionally.
- The original `noble` image (Meso-Star Embree) could not be built here (host
  refused by the network); the baseline uses the same flags with a locally
  compiled Embree.
- libyaml (input parsing), Clipper2 (2D polygons at set-up) and Embree/TBB
  (their own CMake flags, per-ISA dispatch) do not receive `CPU_FLAGS`: they
  are outside the hot path, or already optimised per ISA.
- Embree reports that the application does not enable the FTZ/DAZ modes of
  MXCSR. Enabling them in ssol could speed up computations on denormal
  numbers, but that is a change to Solstice's code, not to the build: not
  done.
- The image requires x86-64-v3: for an older machine, keep `solstice-noble`
  (or rebuild with `EMBREE_ISA=AVX CPU_FLAGS=-O2`).
