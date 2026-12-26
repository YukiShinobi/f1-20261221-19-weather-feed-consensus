"""Exercise the pinned solver CLI and replay a derived race outside the adapter."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from arrivals import replay
from pit_review import price

HERE = Path(__file__).resolve().parent
DATA = (HERE / "race-receipts.csv").read_bytes()
CALLS = (HERE / "race-calls.csv").read_bytes()
STATIONS = ["pit", "east", "hill"]


class SimulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = (SIM / "scenario.py").read_bytes()
        cls.base = (SIM / "synthetic-rain.json").read_bytes()
        cls.rain = replay(DATA, CALLS, STATIONS, 10)
        cls.study = price(cls.rain, cls.base, cls.engine)

    def test_hold_and_window_loss(self):
        self.assertEqual(self.study["unrestricted"]["stops"], [4])
        self.assertEqual(self.study["reference_signal"], 6)
        early, late = (self.study["outcomes"][s] for s in ("6", "7"))
        self.assertEqual(early["plan"]["stops"], [6])
        self.assertEqual(early["loss_ms"], 21400)
        self.assertEqual(late["plan"]["stops"], [8])
        self.assertEqual(late["plan"]["compounds"], ["soft", "inter"])
        self.assertEqual(late["vs_final_gate"], dict(total_ms=22450, pit_ms=0, pace_ms=22450))

    def test_export_matches_direct_solver(self):
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "window.json"
            for outcome in self.study["outcomes"].values():
                file.write_text(json.dumps(outcome["scenario"]), encoding="utf-8")
                raw = subprocess.check_output([sys.executable, str(SIM / "scenario.py"), str(file)])
                self.assertEqual(json.loads(raw)[0], outcome["plan"])

    def test_unresolved_reference_blocks_pricing(self):
        partial = replay(DATA, CALLS, STATIONS, 10, age=0)
        out = price(partial, self.base, self.engine)
        self.assertIn("Unresolved", out["blocked"])
        self.assertNotIn("outcomes", out)

    def test_no_legal_stop_and_no_signal(self):
        # Dry readings leave the soft tyre unable to cover all twelve laps.
        dry = b"\n".join(line.rsplit(b",", 2)[0] + b",0,mm/h" if i else line
                         for i, line in enumerate(DATA.splitlines()))
        report = replay(dry, CALLS, STATIONS, 10)
        out = price(report, self.base, self.engine)
        self.assertIsNone(out["outcomes"]["0"]["plan"])
        self.assertEqual(out["outcomes"]["0"]["scenario"]["wet"], [])
        hard = dict(json.loads(self.base), start="hard")
        feasible = price(report, json.dumps(hard).encode(), self.engine)
        self.assertEqual(feasible["outcomes"]["0"]["plan"]["stops"], [])

    def test_bad_inputs_do_not_masquerade_as_infeasible(self):
        for base, engine in [(self.base, self.engine + b" "), (b'{"laps":11}', self.engine),
                             (b'{"laps":12,"laps":12}', self.engine), (b'{"laps":12}', self.engine)]:
            with self.assertRaises(ValueError):
                price(self.rain, base, engine)


if __name__ == "__main__":
    SIM = Path(sys.argv.pop(1)).resolve()
    unittest.main()
