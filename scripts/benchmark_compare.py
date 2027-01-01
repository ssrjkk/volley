#!/usr/bin/env python3
"""Compare google/benchmark JSON output against a committed baseline.

Usage:
  compare --current current.json --baseline baseline.json [--tolerance 15]
          [--min-ns 500000] [--ignore-regex "(Parallel|Concurrent)"]
  compare --current current.json --save-baseline baseline.json

Benchmarks below --min-ns nanoseconds or matching --ignore-regex are reported
as skipped and never count as regressions: shared CI runners are too noisy
for ns-scale and thread-count-dependent measurements.

Exit codes:
  0  no regressions
  1  at least one benchmark regressed beyond tolerance
  2  baseline missing/empty (run --save-baseline to create one)
  3  invalid arguments/data, failed baseline write, or no comparable results
"""

import argparse
import json
import math
import re
import sys
from pathlib import Path
from shutil import copymode
from tempfile import TemporaryDirectory
from typing import NoReturn

_UNIT_TO_NS = {"ns": 1.0, "us": 1_000.0, "ms": 1_000_000.0, "s": 1_000_000_000.0}


def _duration_ns(value, name, unit="ns"):
    if not isinstance(unit, str) or unit not in _UNIT_TO_NS:
        raise ValueError(f"{name!r}: invalid time unit")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name!r}: invalid duration, expected a positive finite number")
    try:
        duration = float(value) * _UNIT_TO_NS[unit]
    except OverflowError as exc:
        raise ValueError(f"{name!r}: invalid duration, outside numeric range") from exc
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"{name!r}: invalid duration, expected a positive finite number")
    return duration


def _unique_fields(pairs):
    """Reject an ambiguous report rather than silently keeping the last value."""
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON field {key!r}")
        obj[key] = value
    return obj


def median_map(path):
    with open(path, encoding="utf-8") as source:
        data = json.load(source, object_pairs_hook=_unique_fields)
    # Accept either a merged list of runs or a single google/benchmark
    # document ({ "context": ..., "benchmarks": [...] }).
    if isinstance(data, dict):
        data = data.get("benchmarks", [])
    if not isinstance(data, list):
        raise ValueError("benchmarks must be an array")
    out = {}
    for b in data:
        if not isinstance(b, dict):
            raise ValueError("benchmark row must be an object")
        # Google Benchmark reports failed iterations separately from medians.
        # A healthy sibling must not turn an explicit run error into a PASS.
        if b.get("error_occurred") is True:
            raise ValueError(f"{b.get('name')!r}: benchmark run reported an error")
        if b.get("run_type") == "aggregate" and b.get("aggregate_name") == "median":
            name = b.get("name")
            if not isinstance(name, str) or not name:
                raise ValueError("median benchmark must have a nonempty name")
            if name in out:
                raise ValueError(f"duplicate median benchmark {name!r}")
            # Newer Google Benchmark reports distinguish percentage
            # aggregates from time measurements. Legacy timing reports may
            # omit aggregate_unit, but an explicit non-time unit is invalid.
            if b.get("aggregate_unit", "time") != "time":
                raise ValueError(f"{name!r}: median must have a time aggregate unit")
            # Baselines are always nanoseconds, regardless of the report unit.
            out[name] = _duration_ns(b.get("real_time"), name, b.get("time_unit", "ns"))
    return out


def load_baseline(path):
    with open(path, encoding="utf-8") as source:
        data = json.load(source, object_pairs_hook=_unique_fields)
    if not isinstance(data, dict) or not isinstance(data.get("benchmarks"), dict):
        raise ValueError("baseline benchmarks must be an object")
    return {name: _duration_ns(value, name) for name, value in data["benchmarks"].items()}


def write_baseline(path, current):
    blob = {
        "generated_by": "benchmark_compare.py --save-baseline",
        "benchmarks": current,
    }
    # Stage the complete JSON beside the destination. A failed encoding or
    # write must not truncate an existing baseline or publish a partial one.
    destination = Path(path).resolve()
    with TemporaryDirectory(dir=destination.parent) as staging:
        staged = Path(staging) / "baseline.json"
        with staged.open("w", encoding="utf-8") as f:
            json.dump(blob, f, indent=2, sort_keys=True)
            f.write("\n")
        if destination.exists():
            copymode(destination, staged)
        staged.replace(destination)


class _ReportParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # Exit 2 tells automation to regenerate the baseline, not to fix the command.
        self.print_usage(sys.stderr)
        self.exit(3, f"{self.prog}: error: {message}\n")


def main():
    ap = _ReportParser(description=__doc__)
    ap.add_argument("--current", required=True, help="google/benchmark JSON output")
    ap.add_argument("--baseline", help="path to baseline JSON")
    ap.add_argument(
        "--tolerance",
        type=float,
        default=15.0,
        help="allowed relative slowdown in %% (default 15)",
    )
    ap.add_argument(
        "--min-ns",
        type=float,
        default=0.0,
        help="skip benchmarks whose median is below this many ns (noise floor)",
    )
    ap.add_argument(
        "--ignore-regex",
        help="skip benchmarks whose name matches this regex",
    )
    ap.add_argument("--save-baseline", help="write a baseline from --current and exit")
    args = ap.parse_args()
    for option, value in (("--tolerance", args.tolerance), ("--min-ns", args.min_ns)):
        if not math.isfinite(value) or value < 0:
            ap.error(f"{option} must be finite and nonnegative")

    try:
        ignore = re.compile(args.ignore_regex) if args.ignore_regex else None
    except (re.error, OverflowError) as error:
        ap.error(f"invalid --ignore-regex: {error}")

    try:
        current = median_map(args.current)
    except (OSError, ValueError) as error:
        print(f"invalid current benchmark output: {error}", file=sys.stderr)
        return 3
    if not current:
        print("no median samples found in current output", file=sys.stderr)
        return 3

    if args.save_baseline:
        try:
            # The compact baseline drops run context and per-sample details.
            # Do not publish it over the source report through a path alias.
            if Path(args.current).resolve() == Path(args.save_baseline).resolve():
                print("baseline destination is the current report", file=sys.stderr)
                return 3
            write_baseline(args.save_baseline, current)
        except OSError as error:
            print(f"could not save benchmark baseline: {error}", file=sys.stderr)
            return 3
        print(f"baseline written: {len(current)} benchmarks -> {args.save_baseline}")
        return 0

    if not args.baseline:
        ap.error("--baseline is required unless --save-baseline is given")

    try:
        baseline = load_baseline(args.baseline)
    except FileNotFoundError:
        print(f"baseline file not found: {args.baseline}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as error:
        print(f"invalid benchmark baseline: {error}", file=sys.stderr)
        return 3

    if not baseline:
        print("baseline has no benchmarks; run --save-baseline", file=sys.stderr)
        return 2

    common = [(n, current[n], baseline[n]) for n in current if n in baseline]
    if not common:
        # Code 2 instructs CI to generate a baseline. A populated baseline
        # from another suite must not be silently replaced.
        print("current report has no matching benchmarks in the baseline", file=sys.stderr)
        return 3

    regressions = []
    skipped = []
    noisy = []
    for name, cur, base in sorted(common):
        if ignore and ignore.search(name):
            skipped.append(name)
            continue
        if base < args.min_ns or cur < args.min_ns:
            noisy.append(name)
            continue
        pct = (cur - base) / base * 100.0
        print(
            f"{'REGRESS' if pct > args.tolerance else 'ok':8s} {pct:+9.2f}%  "
            f"{name}  cur={cur:>12.3f} base={base:>12.3f} ns"
        )
        if pct > args.tolerance:
            regressions.append((name, cur, base, pct))

    if skipped:
        print(f"ignored (--ignore-regex): {len(skipped)} benchmark(s) skipped")
    if noisy:
        print(f"noise floor (< {args.min_ns:.0f} ns): {len(noisy)} benchmark(s) skipped")

    missing = [
        n for n in sorted(current) if n not in baseline and not (ignore and ignore.search(n))
    ]
    if missing:
        print(f"\nnew benchmarks (no baseline): {', '.join(missing)}")

    compared = len(common) - len(skipped) - len(noisy)
    if compared == 0:
        print("no comparable benchmarks remain after filters", file=sys.stderr)
        return 3
    if regressions:
        print(f"\nFAIL: {len(regressions)} benchmark(s) regressed >{args.tolerance}%")
        return 1
    print(
        f"\nPASS: {compared} benchmark(s) within {args.tolerance}% tolerance "
        f"({len(skipped)} skipped by regex, {len(noisy)} below noise floor)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
