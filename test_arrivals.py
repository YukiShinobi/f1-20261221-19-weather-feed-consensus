"""End-to-end examples and a separate brute-force replay of short random traces."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import random
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from arrivals import replay
from pit_review import page, restricted
from weather import report

HERE = Path(__file__).resolve().parent
SITES = ["pit", "east", "hill"]
DATA = (HERE / "race-receipts.csv").read_bytes()
CALLS = (HERE / "race-calls.csv").read_bytes()
HEADER = DATA.splitlines()[0] + b"\n"


def stamp(s):
    return (datetime(2026, 1, 1) + timedelta(seconds=s)).isoformat() + "Z"


def schedule(*seconds):
    return ("at,lap\n" + "".join(f"{stamp(t)},{i}\n" for i, t in enumerate(seconds, 1))).encode()


def packet(site, observed, received, rate, version=1, unit="mm/h"):
    return f"{site},{stamp(observed)},{stamp(received)},{version},{rate},{unit}\n".encode()


def at(case, second):
    band, = [b for b in case["bands"] if b["from_s"] <= second <= b["to_s"]]
    return band


class ReplayTests(unittest.TestCase):
    def test_correct_then_wrong_then_correct(self):
        r = replay(DATA, CALLS, SITES, 10)
        self.assertEqual((r["packets"], r["retries"]), (40, 1))
        live = r["cases"][0]
        self.assertEqual((live["first_match_s"], live["sustained_match_s"]), (2, 7))
        self.assertEqual([(b["from_s"], b["to_s"], b["first_wet_lap"]) for b in live["bands"]],
                         [(0, 1, 7), (2, 3, 6), (4, 6, 7), (7, 10, 6)])
        self.assertEqual(at(live, 4)["reversed"], [5])
        self.assertEqual(r["final"]["scenario"], dict(laps=12, wet=[[6, 12]]))
        gauges = r["checkpoints"][5]["stations"]
        self.assertEqual(gauges["hill"]["final"]["mm_h"], "1.270")
        self.assertEqual([s["revision"] for s in gauges["east"]["steps"]], [1, 2])

    def test_apparent_match_outlasts_reserve_but_evidence_does_not(self):
        short = replay(DATA, CALLS, SITES, 3)
        case = short["cases"][0]
        self.assertEqual(case["sustained_match_s"], 2)
        self.assertEqual(case["support_s"][5], 7)
        self.assertEqual(case["all_supported_s"], 7)
        self.assertIsNone(short["cases"][1]["support_s"][5])

    def test_equal_vote_with_unseen_revision(self):
        data = HEADER + packet("pit", 0, 0, 1) + packet("hill", 0, 0, 1)
        data += packet("pit", 0, 12, 2, 2) + packet("east", 0, 7, 3)
        case = replay(data, schedule(0), SITES, 10)["cases"][0]
        self.assertEqual(len(case["bands"]), 1)
        self.assertEqual(case["first_match_s"], 0)
        self.assertEqual(case["all_supported_s"], 7)

    def test_outage_keeps_quorum_and_reference(self):
        r = replay(DATA, CALLS, SITES, 10)
        pit, east, hill = r["cases"][1:]
        self.assertIsNone(pit["sustained_match_s"])
        self.assertEqual(east["sustained_match_s"], 7)
        self.assertEqual(at(hill, 10)["unresolved"], [5])
        self.assertEqual(at(hill, 10)["states"][5], "split")
        self.assertEqual(r["checkpoints"][5]["state"], "wet")

    def test_no_future_observations_and_next_checkpoint_seed(self):
        data = HEADER + packet("pit", 2, 2, 1) + packet("pit", 0, 3, 0)
        first, second = replay(data, schedule(0, 10), SITES, 5)["checkpoints"]
        self.assertEqual([x["vote"] for x in first["stations"]["pit"]["steps"]], ["silent", "dry"])
        self.assertEqual(second["stations"]["pit"]["steps"][0]["vote"], "wet")

    def test_revision_order_retry_and_ties(self):
        data = HEADER + packet("pit", 1, 9, 0) + packet("pit", 1, 7, 0.2, 2)
        data += packet("pit", 1, 6, 0.2, 2) + packet("pit", 0, 6, 0, 7)
        steps = replay(data, schedule(5), SITES, 5)["checkpoints"][0]["stations"]["pit"]["steps"]
        self.assertEqual([(x["wait_s"], x["vote"]) for x in steps], [(0, "silent"), (1, "wet")])

    def test_same_instant_in_other_unit_is_retry(self):
        data = HEADER + packet("pit", 0, 5, "0.5", unit="in/h")
        data += packet("pit", 0, 0, "12.7").replace(b"00:00:00Z", b"01:00:00+01:00")
        r = replay(data, schedule(0), SITES, 0)
        self.assertEqual(r["retries"], 1)
        self.assertEqual(r["checkpoints"][0]["stations"]["pit"]["steps"][0]["vote"], "wet")

    def test_blank_blocks_fallback_and_age_uses_measurement_cutoff(self):
        data = HEADER + packet("east", 1, 13, 1) + packet("hill", 0, 13, 1)
        data += packet("pit", 2, 2, 1) + packet("pit", 2, 14, "", 2)
        r = replay(data, schedule(11), SITES, 3, age=10)
        self.assertEqual(at(r["cases"][0], 2)["states"], ["wet"])
        self.assertEqual(at(r["cases"][0], 3)["states"], ["unknown"])
        self.assertEqual(r["checkpoints"][0]["stations"]["hill"]["final"]["vote"], "stale")
        self.assertIsNone(r["final"]["scenario"])

    def test_correction_beyond_reserve_only_changes_reference(self):
        data = HEADER + packet("pit", 0, 0, 0) + packet("east", 0, 0, 0) + packet("hill", 0, 0, 1)
        before = replay(data, schedule(0), SITES, 10)
        after = replay(data + packet("pit", 0, 11, 1, 2), schedule(0), SITES, 10)
        self.assertEqual(before["cases"][0]["bands"][0]["states"], ["dry"])
        self.assertEqual(after["cases"][0]["bands"][0]["states"], ["dry"])
        self.assertIsNone(after["cases"][0]["first_match_s"])
        self.assertEqual(after["checkpoints"][0]["state"], "wet")

    def test_empty_feed_is_unknown_and_lap_gaps_block_final(self):
        r = replay(HEADER, schedule(0), SITES, 0)
        self.assertEqual(r["cases"][0]["bands"][0]["states"], ["unknown"])
        self.assertIsNone(r["cases"][0]["first_match_s"])
        r = replay(DATA, CALLS.replace(b"Z,2\n", b"Z,1\n"), SITES, 0)
        self.assertEqual(r["final"]["unresolved_laps"], [2])
        self.assertIsNone(r["final"]["scenario"])

    def test_reject_invalid_contracts(self):
        for row in [packet("pit", 2, 1, 0), packet("pit", 1, 1, 0, 0),
                    packet("pit", 1, 1, 1) + packet("pit", 1, 2, 0),
                    packet("pit", 0, 0, 1, unit="mm"), packet("pit", 0, 0, "NaN"),
                    packet("west", 0, 0, 1)]:
            with self.subTest(row=row), self.assertRaises(ValueError):
                replay(HEADER + row, schedule(0), SITES, 0)
        for limit in [-1, True, 10, 121]:
            with self.assertRaises(ValueError):
                replay(HEADER, schedule(0, 10), SITES, limit)

    def test_legacy_feed_matches_zero_delay(self):
        raw = (HERE / "synthetic.csv").read_bytes()
        calls = (HERE / "checkpoints.csv").read_bytes()
        rows = [line.split(",") for line in raw.decode().splitlines()[1:]]
        log = HEADER + "".join(f"{n},{t},{t},1,{r},{u}\n" for n, t, r, u in rows).encode()
        for age in [0, 30, 60]:
            old = report(raw, calls, SITES, age=age)
            new = replay(log, calls, SITES, 0, age=age)
            self.assertEqual(new["final"]["scenario"], old["scenario"])
            self.assertEqual(at(new["cases"][0], 0)["states"], [p["state"] for p in old["checkpoints"]])

    def test_seeded_oracle(self):
        rng = random.Random(1451)
        times = (10, 20, 30)
        for trial in range(200):
            sites = SITES + (["west"] if trial % 2 else [])
            raw, rows = [], []
            for site in sites:
                for obs in rng.sample(range(35), 5):
                    for rev in range(1, rng.choice([2, 3])):
                        value = rng.choice(["", 0, 1])
                        receipt = obs + rng.randrange(14)
                        rows.append((site, obs, rev, value, receipt))
                        raw.append(packet(site, obs, receipt, value, rev))
            rng.shuffle(raw)
            r = replay(HEADER + b"".join(raw), schedule(*times), sites, 6, age=9)
            for case in r["cases"]:
                for wait in range(7):
                    expected = []
                    for t in times:
                        votes = []
                        for name in sites:
                            if name == case["offline"]:
                                continue
                            eligible = [(o, v, x) for n, o, v, x, s in rows
                                        if n == name and o <= t and s <= t + wait and t-o <= 9]
                            if eligible and max(eligible)[2] != "":
                                votes.append(max(eligible)[2])
                        half = len(sites) // 2
                        expected.append("wet" if votes.count(1) > half else
                                        "dry" if votes.count(0) > half else
                                        "unknown" if len(votes) <= half else "split")
                    self.assertEqual(at(case, wait)["states"], expected, (trial, wait, case["offline"]))


class ReviewTests(unittest.TestCase):
    def test_closed_windows_and_no_signal(self):
        base = dict(laps=10, pit_windows=[[1, 3], [5, 7], [9, 9]])
        self.assertEqual(restricted(base, 6)["pit_windows"], [[6, 7], [9, 9]])
        self.assertEqual(restricted(base, None)["pit_windows"], [])
        self.assertEqual(restricted(dict(laps=10), 10)["pit_windows"], [])
        self.assertEqual(base["pit_windows"][1], [5, 7])

    def test_embedded_data_cannot_end_script(self):
        dangerous = "</script><script>alert(1)</script>"
        document = page({"compound": dangerous})
        self.assertNotIn(dangerous, document)
        self.assertIn(r"\u003c/script>", document)

    def test_cli_no_overwrite_or_partial_json(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "audit.html"
            cmd = [sys.executable, "pit_review.py", "race-receipts.csv", "race-calls.csv",
                   "--stations", *SITES, "--reserve", "10", "--html", str(path)]
            run = subprocess.run(cmd, cwd=HERE, capture_output=True, check=True)
            self.assertEqual(json.loads(run.stdout)["retries"], 1)
            self.assertNotIn("/*REPORT*/", path.read_text(encoding="utf-8"))
            path.write_text("keep")
            retry = subprocess.run(cmd, cwd=HERE, capture_output=True)
            self.assertEqual((retry.returncode, retry.stdout, path.read_text()), (2, b"", "keep"))
