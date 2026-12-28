"""Replay timing writes against measured or synthetic migration lock intervals."""
import argparse
from bisect import bisect_right
from dataclasses import dataclass
import json
from pathlib import Path
import sys


@dataclass(frozen=True)
class Write:
    name: str
    arrival: int
    duration: int
    budget: int


@dataclass(frozen=True)
class Lock:
    name: str
    start: int
    end: int


def number(record, key, minimum=0):
    value = record[key]
    if type(value) is not int or not minimum <= value <= 10**12:
        raise ValueError(f"{key} must be a whole number in [{minimum}, 10^12]")
    return value


def records(model, key, limit):
    rows = model[key]
    if not isinstance(rows, list) or len(rows) > limit:
        raise ValueError(f"{key} must contain at most {limit} records")
    names = set()
    for row in rows:
        name = row["id"]
        if not isinstance(name, str) or not name.strip() or len(name) > 100 or name in names:
            raise ValueError(f"invalid or duplicate {key} id")
        names.add(name)
        yield name, row


def load(model):
    writes = sorted(
        (Write(name, number(row, "arrival_ms"), number(row, "service_ms", 1),
               number(row, "budget_ms", 1)) for name, row in records(model, "writes", 10000)),
        key=lambda w: w.arrival,
    )
    if not writes:
        raise ValueError("include at least one write")
    locks = [Lock(name, number(row, "start_ms"), number(row, "end_ms", 1))
             for name, row in records(model, "locks", 500)]
    if any(lock.start >= lock.end for lock in locks):
        raise ValueError("every lock needs a positive duration")
    return writes, validate_locks(locks)


def validate_locks(locks):
    ordered = sorted(locks, key=lambda lock: lock.start)
    if any(left.end > right.start for left, right in zip(ordered, ordered[1:])):
        raise ValueError("exclusive migration lock intervals cannot overlap")
    return ordered


def replay(writes, locks):
    ends = [lock.end for lock in locks]
    idle_at = 0
    trace = []
    for write in writes:
        start = max(write.arrival, idle_at)
        i = bisect_right(ends, start)
        blockers = []
        while i < len(locks) and start + write.duration > locks[i].start:
            blockers.append(locks[i].name)
            start = locks[i].end
            i += 1
        idle_at = start + write.duration
        latency = idle_at - write.arrival
        trace.append({
            "id": write.name,
            "start_ms": start,
            "finish_ms": idle_at,
            "latency_ms": latency,
            "missed": latency > write.budget,
            "direct_locks": blockers,
        })
    return trace


def compare(writes, locks, baseline):
    rows = replay(writes, locks)
    for row, reference in zip(rows, baseline):
        row["added_latency_ms"] = row["latency_ms"] - reference["latency_ms"]
        row["new_miss"] = row["missed"] and not reference["missed"]
    return {
        "new_misses": sum(row["new_miss"] for row in rows),
        "total_misses": sum(row["missed"] for row in rows),
        "max_added_latency_ms": max(row["added_latency_ms"] for row in rows),
        "writes": rows,
    }


def report(model, relocate=None, starts=()):
    writes, locks = load(model)
    baseline = replay(writes, [])
    observed = compare(writes, locks, baseline)
    alternatives = []
    if relocate is not None:
        lock = next((lock for lock in locks if lock.name == relocate), None)
        if lock is None or not 1 <= len(starts) <= 25:
            raise ValueError("choose one known lock and supply 1 to 25 candidate starts")
        others = [other for other in locks if other != lock]
        for start in sorted(set(starts)):
            duration = lock.end - lock.start
            number({"candidate": start + duration}, "candidate")
            moved = Lock(relocate, number({"candidate": start}, "candidate"), start + duration)
            try:
                candidate = validate_locks([*others, moved])
            except ValueError:
                alternatives.append({"start_ms": start, "status": "overlap"})
                continue
            result = compare(writes, candidate, baseline)
            alternatives.append({
                "start_ms": start,
                "status": "replayed",
                **{key: value for key, value in result.items() if key != "writes"},
            })
    feasible = [row for row in alternatives if row["status"] == "replayed"]
    best = min(feasible, key=lambda row: (row["total_misses"], row["max_added_latency_ms"], row["start_ms"]),
               default=None)
    return {
        "observed": observed,
        "candidates": alternatives,
        "best_candidate_start_ms": best["start_ms"] if best else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--move")
    parser.add_argument("--to-ms", type=int, action="append", default=[])
    args = parser.parse_args()
    try:
        if bool(args.move) != bool(args.to_ms):
            raise ValueError("--move and --to-ms must be provided together")
        result = report(json.loads(args.trace.read_text(encoding="utf-8")), args.move, args.to_ms)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Invalid trace: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 1 if result["observed"]["total_misses"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
