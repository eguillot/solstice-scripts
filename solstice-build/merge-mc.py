#!/usr/bin/env python3
"""Merge Solstice simulation outputs computed with independent RNG streams.

    merge-mc.py OUT_A OUT_B [OUT_C ...] > merged.txt

Each input is the output of the same solstice command (same plant, receivers
and sun directions) run with a different -G istate=... key, e.g. on two
machines; see README-merge.md. Every value of solstice-output(5) is an estimate
"E SE" over the N experiments of its run. For independent runs i:

    E  = sum(N_i * E_i) / sum(N_i)
    SE = sqrt(sum(N_i^2 * SE_i^2)) / sum(N_i)

Per-primary estimates are weighted by the per-primary sample counts. Receiver
efficiencies are ratios, merged with the same weighted mean (exact when the
runs have equal N, to first order otherwise). "-1 -1" (not computed) must be
-1 in every input. The per-cell estimates of the VTK receiver maps are merged
too; the -g, -p and -r modes are not simulation outputs and are refused.
"""
import math
import sys


def fail(msg):
    sys.exit("merge-mc.py: " + msg)


def is_number(tok):
    """True for any token float() accepts, including nan and inf: a VTK cell
    can hold them (e.g. a 0/0 ratio) and they start with a letter, so the
    first character alone would mistake them for a section keyword."""
    try:
        float(tok)
    except ValueError:
        return False
    return True


def merge_estimates(pairs, weights):
    """pairs: [(E, SE), ...] for one quantity; weights: matching N_i."""
    if all(e == -1 and s == -1 for e, s in pairs):
        return "-1 -1"
    if any(e == -1 and s == -1 for e, s in pairs):
        fail("an estimate is -1 in some inputs only")
    total = sum(weights)
    if total == 0:
        return "%.6g %.6g" % pairs[0]
    mean = sum(w * e for (e, _), w in zip(pairs, weights)) / total
    se = math.sqrt(sum((w * s) ** 2 for (_, s), w in zip(pairs, weights))) / total
    return "%.6g %.6g" % (mean, se)


def merge_line(lines, nfixed, weights, check_fixed=True):
    """Keep the first nfixed tokens, merge the following (E, SE) pairs."""
    toks = [l.split() for l in lines]
    if len({len(t) for t in toks}) != 1 or (len(toks[0]) - nfixed) % 2:
        fail("inputs do not have the same layout:\n  " + "\n  ".join(lines))
    if check_fixed and len({tuple(t[:nfixed]) for t in toks}) != 1:
        fail("inputs describe different entities:\n  " + "\n  ".join(lines))
    out = toks[0][:nfixed]
    for k in range(nfixed, len(toks[0]), 2):
        pairs = [(float(t[k]), float(t[k + 1])) for t in toks]
        out.append(merge_estimates(pairs, weights))
    return " ".join(out)


def main(paths):
    if len(paths) < 2:
        fail("usage: merge-mc.py OUT_A OUT_B [OUT_C ...]")
    files = [open(p).read().splitlines() for p in paths]
    if len({len(f) for f in files}) != 1:
        fail("inputs have different numbers of lines")
    nlines = len(files[0])
    row = 0
    out = []

    def take():
        nonlocal row
        if row >= nlines:
            fail("unexpected end of input")
        lines = [f[row] for f in files]
        row += 1
        return lines

    while row < nlines:
        sun = take()
        if not sun[0].startswith("#--- Sun"):
            fail("expected a sun specification, got: " + sun[0])
        if len(set(sun)) != 1:
            fail("inputs differ in sun specification:\n  " + "\n  ".join(sun))
        out.append(sun[0])

        counts = [list(map(int, l.split())) for l in take()]
        if any(len(c) != 5 for c in counts):
            fail("expected '<#globals> <#receivers> <#primaries> <#samples> <#failed>'")
        if len({tuple(c[:3]) for c in counts}) != 1:
            fail("inputs have different numbers of results")
        nglob, nrcv, nprim = counts[0][:3]
        weights = [c[3] for c in counts]
        out.append("%d %d %d %d %d" % (nglob, nrcv, nprim, sum(weights),
                                       sum(c[4] for c in counts)))

        for _ in range(nglob):                    # <global>: E SE
            out.append(merge_line(take(), 0, weights))
        for _ in range(nrcv):                     # name id area <front> <back>
            out.append(merge_line(take(), 3, weights))
        for _ in range(nprim):                    # name id area #samples cos shadow
            lines = take()
            psamples = [int(l.split()[3]) for l in lines]
            merged = merge_line(lines, 4, psamples, check_fixed=False).split()
            if len({tuple(l.split()[:3]) for l in lines}) != 1:
                fail("inputs describe different primaries")
            merged[3] = str(sum(psamples))
            out.append(" ".join(merged))
        # <rcvXprims-list>: "rcv-id prim-id" + 20 estimates, then the
        # <receiver-maps>, up to the next block.
        while row < nlines and not files[0][row].startswith("#--- Sun"):
            if files[0][row].startswith("# vtk"):
                break
            lines = take()
            if len(lines[0].split()) != 2 + 40:
                fail("unexpected line: " + lines[0][:60])
            out.append(merge_line(lines, 2, weights))
        # VTK receiver maps: geometry lines must be identical; the cells of
        # "SCALARS <name> double 2" sections are "E SE" estimates.
        in_scalars = False
        while row < nlines and not files[0][row].startswith("#--- Sun"):
            lines = take()
            first = lines[0].split()
            # Keyword lines (SCALARS, LOOKUP_TABLE, POINTS, ...) open or close
            # a section; numeric lines, nan and inf included, are data.
            if first and not is_number(first[0]) or lines[0].startswith("#"):
                in_scalars = first[:1] == ["SCALARS"] and first[-1] == "2" \
                    or (in_scalars and first[:1] == ["LOOKUP_TABLE"])
            if in_scalars and len(first) == 2 and is_number(first[0]):
                out.append(merge_line(lines, 0, weights))
            elif len(set(lines)) == 1:
                out.append(lines[0])
            else:
                fail("receiver maps differ outside estimates:\n  " + "\n  ".join(lines))

    print("\n".join(out))


if __name__ == "__main__":
    main(sys.argv[1:])
