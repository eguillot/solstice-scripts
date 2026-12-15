# Running Solstice on several machines and merging the results

Monte-Carlo runs on several machines (here the i9-10900K and the dual Xeon of
`README-avx2.md`) can be combined into one result with the same statistics as
a single run of the total sample count, provided each machine draws from an
independent random stream. The commands below use the `solstice-noble-avx2`
image, but any Solstice 0.11 build works the same way.

## Independent random streams

Solstice has **no seed option**. It has `-G istate=FILE:ostate=FILE`, which
reads and writes the state of its Threefry-4×64 generator (Random123,
counter-based). The file holds 4 counter words, 4 key words, then the
position in the block. The default initial state is `0 0 0 0 0 0 0 0 0`. Two
different keys give **two independent streams**, which is what counter-based
generators are designed for. Checked with Solstice 0.11: `istate=0 0 0 0 0 …` reproduces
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

## Rules for a valid merge

- Same plant and receiver files, same sun directions (`-D` or `-L`/`-T`) and
  same Solstice version on every machine. The images may differ (for example
  `solstice-noble` on one machine and `solstice-noble-avx2` on the other):
  their results are statistically equivalent. `merge-mc.py` checks the scene
  and the sun specification, and refuses inputs whose layout differs.
- One distinct key per machine and per computation. Reusing a key repeats the
  same random numbers and makes the merged standard error wrong (too small).
- `-t` may differ between machines: it changes which numbers each thread
  draws, not the independence between keys.
- A `nan` or `inf` estimate (e.g. a 0/0 ratio in a VTK cell) is merged as a
  number: the result for that quantity is `nan`, or `inf`.
