from pathlib import Path
import unittest

from weather import report


SITES = ["pit", "east", "hill"]
DATA = Path(__file__).with_name("synthetic.csv").read_bytes()
PLAN = Path(__file__).with_name("checkpoints.csv").read_bytes()


def add(site, clock, rate):
    return f"{site},2026-01-10T14:{clock}Z,{rate},mm/h\n".encode()


class RainTests(unittest.TestCase):
    def test_isolated_inch_reading_does_not_move_wet_lap(self):
        r = report(DATA, PLAN, SITES)
        self.assertEqual(r["scenario"], {"laps": 3, "wet": [[2, 3]]})
        self.assertEqual(r["checkpoints"][1]["stations"]["hill"]["mm_h"], 12.7)
        self.assertEqual(r["checkpoints"][1]["median_mm_h"], 0)
        self.assertEqual(r["excursions"][0]["kind"], "isolated")
        self.assertEqual([x["state"] for x in r["spells"]], ["dry", "wet"])

    def test_unordered_offsets_and_threshold(self):
        data = DATA.replace(b"14:01:30Z", b"15:01:30+01:00")
        data = b"\n".join(data.splitlines()[:1] + data.splitlines()[:0:-1])
        r = report(data, PLAN, SITES, threshold="1.2")
        self.assertEqual(r["checkpoints"][3]["state"], "wet")
        self.assertEqual(r["checkpoints"][2]["state"], "dry")

    def test_missing_invalidates_recent_value_and_future_cannot_vote(self):
        r = report(DATA + add("east", "00:25", ""), PLAN, SITES)
        self.assertEqual(r["health"]["east"]["missing"], 2)
        self.assertEqual(r["checkpoints"][1]["state"], "split")
        self.assertIsNone(r["scenario"])
        self.assertEqual(r["unresolved_laps"], [1])

    def test_expiry_boundary(self):
        r = report(DATA, PLAN, SITES, age=30)
        self.assertEqual(r["health"]["pit"], {"ok": 4, "stale": 1})
        self.assertEqual(r["checkpoints"][2]["state"], "unknown")
        self.assertEqual(r["unresolved_laps"], [2])

    def test_reused_reading_and_multiple_distinct_outliers(self):
        more = PLAN.replace(b"14:01:00Z,2", b"14:00:40Z,1\n2026-01-10T14:01:00Z,2")
        self.assertEqual(report(DATA, more, SITES)["excursions"][0]["kind"], "isolated")
        r = report(DATA + add("hill", "00:39", "15"), more, SITES)
        self.assertEqual(r["excursions"][0]["kind"], "sustained")
        self.assertEqual(r["health"]["hill"]["outlier"], 2)

    def test_uncorroborated_and_split_votes(self):
        r = report(DATA + add("west", "00:30", "13"), PLAN, SITES + ["west"])
        self.assertEqual(r["checkpoints"][1]["state"], "split")
        self.assertEqual(r["checkpoints"][1]["outliers"], [])
        self.assertEqual(r["checkpoints"][2]["outliers"], ["west"])
        self.assertEqual(report(DATA, PLAN, SITES + ["west", "gate", "bus"])["health"]["bus"],
                         {"missing": 5})

    def test_edge_spike(self):
        plan = b"\n".join(PLAN.splitlines()[:3])
        self.assertEqual(report(DATA, plan, SITES)["excursions"][0]["kind"], "candidate")

    def test_missing_laps_block_projection(self):
        r = report(DATA, PLAN.replace(b"Z,2", b"Z,3"), SITES)
        self.assertEqual(r["unresolved_laps"], [2])
        self.assertIsNone(r["scenario"])

    def test_identity_and_schema(self):
        for bad in (DATA + add("pit", "00:00", "1"), DATA + add("other", "00:05", "0"),
                    DATA.replace(b"in/h", b"mm"), DATA + add("pit", "00:07", "-1"),
                    DATA.replace(b"Z,", b","), DATA.replace(b"0.5", b"NaN")):
            with self.assertRaises(ValueError):
                report(bad, PLAN, SITES)
        with self.assertRaises(ValueError):
            report(DATA, PLAN, SITES + ["pit"])
        with self.assertRaises(ValueError):
            report(DATA, PLAN.replace(b"00:30", b"00:00"), SITES)
