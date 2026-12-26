"""Replay a fixed measurement cutoff with a variable delivery deadline."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from itertools import groupby
import re

from weather import checkpoints, consensus, lap_summary, observation, table, utc, validate_policy


@dataclass(frozen=True)
class Packet:
    station: str
    observed: datetime
    received: datetime
    revision: int
    rate: Decimal | None

    @property
    def rank(self):
        return self.observed, self.revision


def deliveries(data, stations):
    unique = {}
    retries = 0
    header = "station observed_at received_at revision rate unit"
    for name, stamp, receipt, version, rate, unit in table(data, header):
        at, value = observation(name, stamp, rate, unit, stations)
        received = utc(receipt)
        if received < at:
            raise ValueError(f"{name}: receipt precedes observation")
        if not re.fullmatch("[1-9][0-9]{0,8}", version):
            raise ValueError("revision must be a positive integer of at most nine digits")
        packet = Packet(name, at, received, int(version), value)
        key = name, packet.rank
        old = unique.get(key)
        if old:
            if old.rate != value:
                raise ValueError(f"{name} {stamp} v{version}: conflicting retry")
            retries += 1
            if old.received <= received:
                continue
        unique[key] = packet
    return sorted(unique.values(), key=lambda p: (p.received, p.station, p.rank)), retries


def detail(packet, at, age, threshold):
    if packet is None:
        return dict(vote="silent")
    seconds = int((at - packet.observed).total_seconds())
    if packet.rate is None:
        vote = "cleared"
    elif seconds > age:
        vote = "stale"
    else:
        vote = "wet" if packet.rate >= threshold else "dry"
    return dict(vote=vote, observed_at=packet.observed.isoformat(),
                received_at=packet.received.isoformat(), revision=packet.revision,
                available_s=max(0, int((packet.received - at).total_seconds())),
                age_s=seconds, mm_h=str(packet.rate) if packet.rate is not None else None)


def update(latest, packet):
    old = latest.get(packet.station)
    if not old or packet.rank > old.rank:
        latest[packet.station] = packet
        return True
    return False


def evidence(packets, schedule, stations, age, threshold, limit):
    # Advance separate receipt and observation cursors. The lookahead must
    # never consume a future observation or mutate the next checkpoint's seed.
    by_time = sorted(packets, key=lambda p: p.rank)
    live, final = {}, {}
    i = j = 0
    for at, lap in schedule:
        while i < len(packets) and packets[i].received <= at:
            update(live, packets[i])
            i += 1
        while j < len(by_time) and by_time[j].observed <= at:
            update(final, by_time[j])
            j += 1
        versions = {}
        for name in stations:
            versions[name] = {
                "final": detail(final.get(name), at, age, threshold),
                "steps": [dict(wait_s=0, **detail(live.get(name), at, age, threshold))]
            }
        trial = live.copy()
        k = i
        while k < len(packets) and packets[k].received - at <= timedelta(seconds=limit):
            k += 1
        for when, batch in groupby(packets[i:k], key=lambda p: p.received):
            # All messages stamped in the same second become visible together.
            changed = set()
            for packet in batch:
                if packet.observed <= at and update(trial, packet):
                    changed.add(packet.station)
            for name in sorted(changed):
                step = detail(trial[name], at, age, threshold)
                versions[name]["steps"].append(dict(wait_s=int((when - at).total_seconds()), **step))
        yield dict(lap=lap, at=at.isoformat(), stations=versions)


def timeline(point, quorum):
    """Vote once per receipt boundary, including all single-gauge losses."""
    changes = {}
    for name, track in point["stations"].items():
        for step in track["steps"]:
            changes.setdefault(step["wait_s"], {})[name] = step["vote"]
    votes = {}
    for second, batch in sorted(changes.items()):
        votes.update(batch)
        wet = list(votes.values()).count("wet")
        dry = list(votes.values()).count("dry")
        states = {None: consensus(wet, dry, quorum)}
        for name, vote in votes.items():
            states[name] = consensus(wet - (vote == "wet"), dry - (vote == "dry"), quorum)
        yield second, states


def window(points, states, start, end):
    changed, unresolved, reversed_votes = [], [], []
    signal = None
    for i, (point, state) in enumerate(zip(points, states)):
        if signal is None and state == "wet":
            signal = point["lap"]
        if state != point["state"]:
            changed.append(i)
            if {state, point["state"]} == {"wet", "dry"}:
                reversed_votes.append(i)
        if state in ("unknown", "split"):
            unresolved.append(i)
    return dict(from_s=start, to_s=end, first_wet_lap=signal,
                states=states.copy(), changed=changed, reversed=reversed_votes,
                unresolved=unresolved)


def support_time(point, quorum, offline):
    """When did an actual majority of final versions reach the desk?"""
    if point["state"] not in ("wet", "dry"):
        return None
    times = sorted(track["final"]["available_s"]
                   for name, track in point["stations"].items()
                   if name != offline and track["final"]["vote"] == point["state"])
    return times[quorum - 1] if len(times) >= quorum else None


def sweep(points, stations, quorum, limit):
    events = {}
    for index, point in enumerate(points):
        for wait, states in timeline(point, quorum):
            events.setdefault(wait, {})[index] = states
    edges = sorted(events) + [limit + 1]
    for offline in [None, *stations]:
        bands = []
        current = [None] * len(points)
        for start, stop in zip(edges, edges[1:]):
            for index, states in events[start].items():
                current[index] = states[offline]
            if bands and current == bands[-1]["states"]:
                bands[-1]["to_s"] = stop - 1
            else:
                bands.append(window(points, current, start, stop - 1))
        matches = [b for b in bands if not b["changed"] and not b["unresolved"]]
        support = [support_time(p, quorum, offline) for p in points]
        yield dict(offline=offline, bands=bands, support_s=support,
                   all_supported_s=max(support) if None not in support else None,
                   first_match_s=matches[0]["from_s"] if matches else None,
                   sustained_match_s=bands[-1]["from_s"] if matches and matches[-1] is bands[-1] else None)


def replay(data, schedule, stations, limit, age=60, threshold="0.2"):
    quorum = validate_policy(stations, age, threshold)
    if type(limit) is not int or not 0 <= limit <= 120:
        raise ValueError("reserve 0–120 whole seconds for delivery")
    plan = list(checkpoints(schedule))
    if len(plan) > 400:
        raise ValueError("use at most 400 checkpoints per study")
    if any((b[0] - a[0]).total_seconds() <= limit for a, b in zip(plan, plan[1:])):
        raise ValueError("delivery reserve must end before the next checkpoint")
    packets, retries = deliveries(data, stations)
    points = list(evidence(packets, plan, stations, age, Decimal(threshold), limit))
    for point in points:
        votes = [track["final"]["vote"] for track in point["stations"].values()]
        point["state"] = consensus(votes.count("wet"), votes.count("dry"), quorum)
    return dict(receipts_sha256=sha256(data).hexdigest(), schedule_sha256=sha256(schedule).hexdigest(),
                packets=len(packets), retries=retries,
                policy=dict(stations=stations, quorum=quorum, max_age_s=age,
                            wet_mm_h=threshold, reserve_s=limit),
                checkpoints=points, final=lap_summary(points),
                cases=list(sweep(points, stations, quorum, limit)))
