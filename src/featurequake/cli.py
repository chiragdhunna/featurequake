from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import sys
import warnings
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from featurequake import __version__
from featurequake.check import KINDS, explore
from featurequake.history import FAULTS
from featurequake.platforms import PLATFORMS, make


def _story(failure) -> list[str]:
    return [f"{a.now:4d}  {a}" for a in failure.history]


def _test(args) -> int:
    result = explore(make(args.platform), args.cases, args.length, args.faults, args.seed)
    print(f"{result['cases']} histories, {result['failed']} with anomalies")
    for kind, failure in result["examples"].items():
        print(f"\n{failure.anomaly}")
        print(f"seen in {result['counts'][kind]} histories; smallest story:")
        print("\n".join("  " + line for line in _story(failure)))
    return 1 if result["failed"] else 0


def _bench_one(job: tuple[str, int]) -> dict:
    name, cases = job
    warnings.simplefilter("ignore")
    logging.disable(logging.WARNING)
    result = explore(make(name), cases)
    return {
        "what": PLATFORMS[name][0],
        "cases": result["cases"],
        "failed": result["failed"],
        "counts": {k: n for k, n in result["counts"].items() if n},
        "examples": {
            k: {"anomaly": str(f.anomaly), "story": _story(f)}
            for k, f in result["examples"].items()
        },
    }


def _bench(args) -> int:
    has_feast = importlib.util.find_spec("feast") is not None
    names = [n for n in PLATFORMS if has_feast or not n.startswith("feast")]
    jobs = [(n, args.feast_cases if n.startswith("feast") else args.cases) for n in names]
    with ProcessPoolExecutor(args.workers) as pool:
        out = dict(zip(names, pool.map(_bench_one, jobs), strict=True))
    for name, r in out.items():
        shown = ", ".join(f"{k} {n}" for k, n in r["counts"].items()) or "no anomalies"
        print(f"{name:<20} {r['cases']:>4} histories  {shown}")
    if not has_feast:
        print("Feast is not installed: uv sync --extra feast")
    if args.out:
        data: dict = {"platforms": out}
        if any(n.startswith("feast") for n in out):
            from importlib.metadata import version

            data["feast_version"] = version("feast")
        Path(args.out).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return 0


def _list(args) -> int:
    print("Platforms:")
    for name, (what, _) in PLATFORMS.items():
        print(f"  {name:<20} {what}")
    print("Anomalies:")
    for name, what in KINDS.items():
        print(f"  {name:<20} {what}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="featurequake", description="Shake a feature platform and check its answers"
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(required=True)
    p = sub.add_parser("test", help="test one platform")
    p.add_argument("platform", help="a bundled name, or file.py:ClassName")
    p.add_argument("--cases", type=int, default=300)
    p.add_argument("--length", type=int, default=30)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--faults", nargs="*", choices=FAULTS, help="default: all")
    p.set_defaults(run=_test)
    p = sub.add_parser("bench", help="test every bundled platform")
    p.add_argument("--cases", type=int, default=1000)
    p.add_argument("--feast-cases", type=int, default=40)
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--out")
    p.set_defaults(run=_bench)
    p = sub.add_parser("list", help="show platforms and anomalies")
    p.set_defaults(run=_list)
    args = parser.parse_args(argv)
    warnings.simplefilter("ignore")
    logging.disable(logging.WARNING)
    try:
        return args.run(args)
    except (ValueError, OSError) as error:
        print(f"featurequake: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
