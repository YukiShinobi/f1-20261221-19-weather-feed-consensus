"""Reconstruct circuit rainfall at scheduled checkpoints, using local files only."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
from statistics import median


def table(data, header):
    rows = csv.reader(StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    if next(rows, None) != header.split():
        raise ValueError("expected columns " + header)
    for row in rows:
        if len(row) != len(header.split()) or any(x != x.strip() for x in row):
            raise ValueError(f"bad columns or surrounding spaces at line {rows.line_num}")
        yield row


def utc(value):
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(Z|[+-]\d\d:\d\d)", value):
        raise ValueError("use whole seconds with a UTC offset")
    if not value.endswith("Z") and (int(value[-2:]) >= 60 or int(value[-5:-3]) >= 24):
        raise ValueError("invalid UTC offset")
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def observation(name, stamp, rate, unit, stations):
    if name not in stations or unit not in ("mm/h", "in/h"):
        raise ValueError(f"unknown station or rate unit at {stamp}")
    if rate and not re.fullmatch(r"[0-9]{1,6}(\.[0-9]{1,6})?", rate):
        raise ValueError(f"invalid rate at {name} {stamp}")
    scale = Decimal("25.4") if unit == "in/h" else 1
    return utc(stamp), Decimal(rate) * scale if rate else None


def feeds(data, stations):
    readings = {name: {} for name in stations}
    for name, stamp, rate, unit in table(data, "station observed_at rate unit"):
        instant, value = observation(name, stamp, rate, unit, readings)
        if instant in readings[name]:
            raise ValueError(f"duplicate observation at {name} {stamp}")
        readings[name][instant] = value
    return {k: sorted(v.items(), reverse=True) for k, v in readings.items()}


def checkpoints(data):
    last, previous = None, 0
    for stamp, lap in table(data, "at lap"):
        at = utc(stamp)
        if last is not None and at <= last:
            raise ValueError("checkpoints must advance")
        if not re.fullmatch("[0-9]{1,3}", lap) or not max(1, previous) <= int(lap) <= 200:
            raise ValueError("expected nondecreasing lap numbers from 1 to 200")
        previous, last = int(lap), at
        yield at, previous
    if not last:
        raise ValueError("empty checkpoint schedule")


def consensus(wet, dry, quorum):
    if wet + dry < quorum:
        return "unknown"
    return "wet" if wet >= quorum else "dry" if dry >= quorum else "split"


def compare(values, quorum, threshold, tolerance):
    if len(values) < quorum:
        return "unknown", None, []
    centre = median(values.values())
    wet = sum(x >= threshold for x in values.values())
    state = consensus(wet, len(values) - wet, quorum)
    # Require a compact group of peers. A two-way split cannot identify a culprit.
    suspects = [name for name, x in values.items() if abs(x - centre) > tolerance]
    if len(suspects) != 1:
        return state, centre, []
    peers = [x for name, x in values.items() if name != suspects[0]]
    if len(peers) < quorum or max(peers) - min(peers) > tolerance:
        suspects = []
    return state, centre, suspects


def excursions(frames, stations, tolerance):
    """Group consecutive outliers. Confirm a spike only with observations either side."""
    for name in stations:
        start = None
        for i in range(len(frames) + 1):
            if i < len(frames) and name in frames[i]["outliers"]:
                if start is None:
                    start = i
                continue
            if start is None:
                continue
            stamps = {f["stations"][name]["observed_at"] for f in frames[start:i]}
            bounded = (start > 0 and i < len(frames) and
                       all(f["stations"][name]["status"] == "ok" and
                           f["state"] in ("dry", "wet") and abs(Decimal(str(f["stations"][name]["mm_h"])) -
                                   Decimal(str(f["median_mm_h"]))) <= tolerance
                           and not f["outliers"]
                           for f in (frames[start - 1], frames[i])))
            kind = "sustained" if len(stamps) > 1 else "candidate"
            if bounded and len(stamps) == 1:
                before, after = frames[start - 1], frames[i]
                if (before["stations"][name]["observed_at"] not in stamps and
                        after["stations"][name]["observed_at"] not in stamps):
                    kind = "isolated"
            yield {"station": name, "from": frames[start]["at"], "to": frames[i-1]["at"],
                   "observations": len(stamps), "kind": kind}
            start = None


def lap_summary(frames):
    grouped = {}
    spells = []
    for f in frames:
        state = f["state"]
        grouped.setdefault(f["lap"], set()).add(state)
        if not spells or spells[-1]["state"] != state:
            spells.append({"from": f["at"], "state": state})
        spells[-1]["to"] = f["at"]
    uncertain, wet = [], []
    for lap in range(1, max(grouped) + 1):
        states = grouped.get(lap, set())
        if not states or states - {"dry", "wet"}:
            uncertain.append(lap)
        elif "wet" in states:
            if wet and wet[-1][1] == lap - 1:
                wet[-1][1] = lap
            else:
                wet.append([lap, lap])
    return {"spells": spells, "unresolved_laps": uncertain,
            "scenario": None if uncertain else {"laps": max(grouped), "wet": wet}}


def validate_policy(stations, age, threshold, tolerance="2"):
    if (not 3 <= len(stations) <= 32 or len(set(stations)) != len(stations)
            or any(not re.fullmatch("[A-Za-z0-9_-]{1,32}", s) for s in stations)):
        raise ValueError("supply 3–32 distinct station IDs")
    if type(age) is not int or not 0 <= age <= 86400:
        raise ValueError("maximum age must be 0–86400 seconds")
    for value in (threshold, tolerance):
        if not re.fullmatch(r"[0-9]{1,6}(\.[0-9]{1,6})?", value) or Decimal(value) <= 0:
            raise ValueError("expected positive mm/h limits with up to six decimal places")
    return len(stations) // 2 + 1


def report(data, schedule, stations, age=60, threshold="0.2", tolerance="2"):
    quorum = validate_policy(stations, age, threshold, tolerance)
    pending = feeds(data, stations)
    latest, frames = {}, []
    health = {name: Counter() for name in stations}
    for at, lap in checkpoints(schedule):
        values, details = {}, {}
        for name, queue in pending.items():
            while queue and queue[-1][0] <= at:
                latest[name] = queue.pop()
            observed, rate = latest.get(name, (None, None))
            seconds = int((at - observed).total_seconds()) if observed else None
            status = "missing"
            if rate is not None:
                status = "stale" if seconds > age else "ok"
                if status == "ok":
                    values[name] = rate
            details[name] = {"status": status, "age_s": seconds,
                             "observed_at": observed.isoformat() if observed else None,
                             "mm_h": float(rate) if rate is not None else None}
            health[name][status] += 1
        state, centre, suspects = compare(values, quorum, Decimal(threshold), Decimal(tolerance))
        for name in suspects:
            health[name]["outlier"] += 1
        frames.append({"at": at.isoformat(), "lap": lap, "state": state,
                       "median_mm_h": float(centre) if centre is not None else None,
                       "stations": details, "outliers": suspects})
    return {"readings_sha256": sha256(data).hexdigest(), "schedule_sha256": sha256(schedule).hexdigest(),
            "policy": {"stations": stations, "quorum": quorum, "max_age_s": age,
                       "wet_mm_h": threshold, "tolerance_mm_h": tolerance},
            "health": health, "excursions": list(excursions(frames, stations, Decimal(tolerance))),
            **lap_summary(frames), "checkpoints": frames}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("readings", type=Path)
    parser.add_argument("schedule", type=Path)
    parser.add_argument("--stations", nargs="+", required=True)
    parser.add_argument("--age", type=int, default=60)
    parser.add_argument("--wet", default="0.2")
    parser.add_argument("--tolerance", default="2")
    args = parser.parse_args()
    try:
        print(json.dumps(report(args.readings.read_bytes(), args.schedule.read_bytes(),
                                args.stations, args.age, args.wet, args.tolerance), indent=2))
    except (ValueError, OSError, OverflowError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
