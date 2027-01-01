#!/usr/bin/env python3
"""Minimal HTTP load probe for the Sootak API edge.

Drives the unauthenticated, dependency-light surfaces (``/health/live`` by
default) with bounded concurrency and reports latency percentiles + error
rate as JSON. Exit code is non-zero when the error rate exceeds the
threshold, so it can gate a deploy smoke step.

This is an edge smoke/load sanity tool, not a replacement for a full load
suite against staged data: authenticated/transcription load requires a
seeded environment (see docs/operations.md).

Usage:
    python scripts/load_test.py --base-url http://127.0.0.1:8000 \
        --concurrency 20 --duration 10 --path /health/live --path /metrics
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time

import httpx


async def _worker(
    client: httpx.AsyncClient,
    paths: list[str],
    deadline: float,
    latencies: list[float],
    errors: list[str],
) -> None:
    index = 0
    while time.monotonic() < deadline:
        path = paths[index % len(paths)]
        index += 1
        started = time.monotonic()
        try:
            response = await client.get(path)
            latencies.append((time.monotonic() - started) * 1000.0)
            if response.status_code >= 500:
                errors.append(f"{path} -> {response.status_code}")
        except Exception as exc:
            latencies.append((time.monotonic() - started) * 1000.0)
            errors.append(f"{path} -> {type(exc).__name__}")


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    rank = min(len(sorted_values) - 1, int(pct / 100 * len(sorted_values)))
    return sorted_values[rank]


async def _run(args: argparse.Namespace) -> int:
    deadline = time.monotonic() + args.duration
    latencies: list[float] = []
    errors: list[str] = []
    timeout = httpx.Timeout(10.0)
    async with httpx.AsyncClient(base_url=args.base_url, timeout=timeout) as client:
        await asyncio.gather(
            *(
                _worker(client, args.path, deadline, latencies, errors)
                for _ in range(args.concurrency)
            )
        )
    latencies.sort()
    total = len(latencies)
    error_rate = len(errors) / total if total else 1.0
    summary = {
        "base_url": args.base_url,
        "paths": args.path,
        "concurrency": args.concurrency,
        "duration_sec": args.duration,
        "requests": total,
        "rps": round(total / args.duration, 2) if args.duration else 0,
        "errors": len(errors),
        "error_rate": round(error_rate, 4),
        "latency_ms": {
            "p50": round(_percentile(latencies, 50), 2),
            "p95": round(_percentile(latencies, 95), 2),
            "p99": round(_percentile(latencies, 99), 2),
            "max": round(max(latencies), 2) if latencies else 0,
            "mean": round(statistics.fmean(latencies), 2) if latencies else 0,
        },
    }
    print(json.dumps(summary, indent=2))
    if errors:
        print(f"sample errors: {errors[:5]}", file=sys.stderr)
    return 1 if error_rate > args.max_error_rate else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--concurrency", type=int, default=20)
    parser.add_argument("--duration", type=int, default=10, help="seconds")
    parser.add_argument(
        "--path",
        action="append",
        default=None,
        help="path to hammer (repeatable; default /health/live)",
    )
    parser.add_argument("--max-error-rate", type=float, default=0.01)
    args = parser.parse_args()
    if not args.path:
        args.path = ["/health/live"]
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
