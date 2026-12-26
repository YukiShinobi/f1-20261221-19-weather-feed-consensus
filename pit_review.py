"""Price lost pit opportunities from a delayed rain feed, entirely offline."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from arrivals import replay

# Race-strategy-simulator main, ea7d6b0e334c957f8125bf3b5208515f98bfde4e
ENGINE = "992fe17277f12bc19edef7006fd63e6c171162fca759723911de08912f52dda7"
INFEASIBLE = "error: no feasible strategy within tyre life, pit windows and two stops"


def unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate scenario field {key}")
        out[key] = value
    return out


def solve(folder, model):
    path = folder / "race.json"
    path.write_text(json.dumps(model), encoding="utf-8")
    run = subprocess.run([sys.executable, "-I", str(folder / "scenario.py"), str(path)],
                         capture_output=True, timeout=15, encoding="utf-8", cwd=folder)
    if run.returncode:
        error = run.stderr.strip().splitlines()
        if run.returncode == 2 and error and error[-1] == "scenario.py: " + INFEASIBLE:
            return None
        raise ValueError("strategy validation failed: " + (error[-1] if error else "no response"))
    return json.loads(run.stdout)[0]


def restricted(model, signal):
    """The first wet vote releases the hold, but never opens a closed lap."""
    windows = model.get("pit_windows", [[1, model["laps"] - 1]])
    remaining = [[max(a, signal), b] for a, b in windows if signal is not None and b >= signal]
    return dict(model, pit_windows=remaining)


def price(report, base, engine):
    if sha256(engine).hexdigest() != ENGINE:
        raise ValueError("use the documented simulator revision (scenario.py byte mismatch)")
    template = json.loads(base.decode("utf-8-sig"), object_pairs_hook=unique)
    if not isinstance(template, dict) or template.get("laps") != report["checkpoints"][-1]["lap"]:
        raise ValueError("race length must match the last scheduled lap")
    metadata = dict(scenario_sha256=sha256(base).hexdigest(), engine_sha256=ENGINE)
    final = report["final"]["scenario"]
    if not final:
        return dict(metadata, blocked="Unresolved reference laps. No pace comparison.")
    model = dict(template, wet=final["wet"])
    reference = next((p["lap"] for p in report["checkpoints"] if p["state"] == "wet"), None)
    signals = {b["first_wet_lap"] for case in report["cases"] for b in case["bands"]}
    outcomes = {}
    with TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        (folder / "scenario.py").write_bytes(engine)
        best = solve(folder, model)
        if best is None:
            return dict(metadata, blocked="Even the unrestricted race is infeasible.")
        cache = {}
        for signal in sorted(signals | {reference}, key=lambda x: x or 0):
            config = restricted(model, signal)
            key = tuple(map(tuple, config["pit_windows"]))
            if key not in cache:
                cache[key] = solve(folder, config)
            plan = cache[key]
            outcomes[str(signal or 0)] = dict(scenario=config, plan=plan,
                                              loss_ms=plan["total_ms"] - best["total_ms"] if plan else None)
    target = outcomes[str(reference or 0)]["plan"]
    for result in outcomes.values():
        plan = result["plan"]
        if plan and target:
            pit = sum(a["pit_ms"] - b["pit_ms"] for a, b in zip(plan["ledger"], target["ledger"]))
            delta = plan["total_ms"] - target["total_ms"]
            result["vs_final_gate"] = dict(total_ms=delta, pit_ms=pit, pace_ms=delta - pit)
    return dict(metadata, unrestricted=best, reference_signal=reference, outcomes=outcomes)


def page(report):
    template = Path(__file__).with_name("review.html").read_text(encoding="utf-8")
    # Data is inert even when a compound name contains closing tags.
    payload = json.dumps(report, ensure_ascii=True, separators=(",", ":")).replace("<", r"\u003c")
    return template.replace("/*REPORT*/", payload, 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    parser.add_argument("schedule", type=Path)
    parser.add_argument("--stations", nargs="+", required=True)
    parser.add_argument("--reserve", type=int, required=True, help="whole seconds before commitment")
    parser.add_argument("--age", type=int, default=60)
    parser.add_argument("--wet", default="0.2")
    parser.add_argument("--simulator", type=Path, help="pinned sibling simulator directory")
    parser.add_argument("--base", type=Path, help="race JSON (defaults to simulator synthetic-rain.json)")
    parser.add_argument("--html", type=Path, help="new offline report path")
    args = parser.parse_args()
    if args.base and not args.simulator:
        parser.error("--base needs --simulator")
    try:
        report = replay(args.receipts.read_bytes(), args.schedule.read_bytes(), args.stations,
                        args.reserve, args.age, args.wet)
        if args.simulator:
            base = args.base or args.simulator / "synthetic-rain.json"
            report["strategy"] = price(report, base.read_bytes(), (args.simulator / "scenario.py").read_bytes())
        if args.html:
            document = page(report)
            with args.html.open("x", encoding="utf-8") as out:
                out.write(document)
        print(json.dumps(report, indent=2))
    except (ValueError, OSError, OverflowError, csv.Error, subprocess.TimeoutExpired) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
