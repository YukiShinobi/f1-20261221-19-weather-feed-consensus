# Circuit rainfall consensus

[Replay a late rain call](#would-the-pit-wall-have-known-in-time) · [Check gauge spikes](#run-the-synthetic-briefing) · [Run the tests](#reproduce-the-checks)

At 14:00:30 the hill station reports **12.7 mm/h**. The other two still read zero. Half a minute later the hill gauge returns to zero. Rain reaches a majority of stations on lap 2.

![Three stations with a single high reading on lap 1 and agreement on lap 2](rain.svg)

## Would the pit wall have known in time?

**Waiting two seconds gives the right answer for the wrong reason.** At the lap 6 cutoff, only East is reporting rain. Pit joins it two seconds later. East corrects its reading to zero at four seconds. Hill finally supplies the second wet vote at seven seconds. The end-of-day record hides both reversals.

Run this invented twelve-lap incident locally with Python 3.10+ and the standard library. The weather analysis works on its own. For lap costs, use a sibling checkout of [Race-strategy-simulator at ea7d6b0](https://github.com/YukiShinobi/Race-strategy-simulator/tree/ea7d6b0e334c957f8125bf3b5208515f98bfde4e) with unmodified LF line endings. Omit the simulator argument for weather alone.

```sh
mkdir -p local-data
python pit_review.py race-receipts.csv race-calls.csv --stations pit east hill \
  --reserve 10 --simulator ../Race-strategy-simulator \
  --html local-data/review.html > local-data/study.json
```

Open the generated HTML offline. Use a new HTML filename for another run. The [public strategy demo](https://yuki-motorsport-lab.vercel.app/#strategy) shows the original simulator inputs. This receipt experiment runs locally.

| Receipt allowance | Lap 6 vote | First wet lap | Best stop after lap | Race time | Extra vs final signal |
| --- | --- | ---: | ---: | ---: | ---: |
| 0–1 s | Dry | 7 | 8 | 1,242.000 s | 22.450 s |
| 2–3 s | Wet | 6 | 6 | 1,219.550 s | 0 |
| 4–6 s | Dry | 7 | 8 | 1,242.000 s | 22.450 s |
| 7–10 s | Wet | 6 | 6 | 1,219.550 s | 0 |

**Interview walkthrough.** Select 2 s and inspect the East revision. Move to 4 s. A newer revision reverses the decision even though the number of reporting stations stays the same. At 7 s, disconnect Pit. East and Hill split, and lap 7 is outside the allowed stop windows. The car spends two extra wet laps on softs. Compare the pit charges and pace ledger, then save the scenario JSON and run it through the simulator's original `scenario.py` CLI.

Three comparisons answer different questions.

- The unconstrained simulator can plan ahead and stop under the safety car after lap 4 in 1,198.150 s. Waiting for the first wet signal in the final record costs **21.400 s** even with instant delivery.
- Missing that signal until lap 7 adds a further **22.450 s** entirely in track pace. Both gated runs pay 21 s in the pits. The model uses the same final wet laps in both runs.
- A short reserve can hide a later correction. Try `--reserve 3`. Agreement lasts from 2 s through the tested limit, but a majority of the final readings still takes 7 s. That distinction is visible only in retrospect.

### How a packet becomes a vote

Use the exact headers in [race-receipts.csv](race-receipts.csv) and [race-calls.csv](race-calls.csv). The station roster, UTC format, units, missing values and age rules below apply. Use local files you have permission to analyse. Keep the source, licence and acquisition date with any private recording.

1. Identify an observation by station and measurement instant. A higher positive revision (1–999999999) replaces a lower one at that instant. Equivalent retries count once at their earliest receipt after unit conversion. Conflicting retries, clock reversal and malformed rows reject the file. A blank clears the vote. A late revision of an older observation cannot displace a newer sample.
2. At each scheduled cutoff, admit only observations made by that instant and received by cutoff plus the selected wait, inclusive. Age is measured at cutoff. Receipts in the same second are simultaneous. The fixture deliberately includes a new East measurement one second **after** cutoff. Its quick delivery cannot alter this checkpoint.
3. `arrivals.py` walks the measurement and receipt clocks separately. It recomputes votes only at receipt boundaries, subtracts each station's vote in turn without changing quorum, and joins adjacent seconds with identical checkpoint states. This avoids assuming more time always helps. Use 0–120 whole seconds of reserve ending before the next checkpoint, up to 400 checkpoints. Each cutoff must really have that much lead before commitment.
4. In JSON, `cases[0]` keeps all gauges. Other cases disconnect one gauge throughout. Each band's `changed`, `reversed` and `unresolved` list zero-based checkpoint indices. Matching requires every scheduled vote to be conclusive and equal to the final full-roster vote. `support_s` is when enough of the exact final versions arrived for each checkpoint, even beyond the reserve. Null means no such majority. A final revision can still be wrong.
5. `pit_review.py` substitutes the final wet ranges in the supplied race, intersects its pit windows with laps from the first received wet majority onwards and passes each distinct window set to the pinned solver. A split or unknown cannot release the hold. Once released it stays open subject to the original windows. No signal permits only a no-stop race. In `strategy.outcomes` the key is the first wet lap or 0 for no signal. A null plan means infeasible. Unresolved or skipped reference laps block pricing altogether.

The default race is the sibling project's synthetic example. Use `--base path/to/race.json` for a matching-length scenario. The offline adapter verifies the solver bytes and records SHA-256 digests of the inputs and engine. The HTML contains the analysis data. Keep private reports under `local-data/`.

**Limits.** The first wet signal is a toy release rule. The optimizer knows the full subsequent conditions and can stop later. This estimates the minimum time cost of a restriction under those assumptions. It cannot predict driver response, drainage, future rain or real race performance. Outages remove information while leaving the simulated weather fixed. The receipt study, fixtures and checks are AI-assisted student portfolio work.

### Reproduce the checks

```sh
python -m unittest -v
python check_simulator.py ../Race-strategy-simulator -v
```

The 25 local tests include the original weather suite and a brute-force comparison across 200 seeded logs, three checkpoints, seven waits and all single-station outages. Five integration tests exercise the pinned solver, independent JSON replay, an impossible stint, missing weather and invalid configurations. The [workflow](.github/workflows/rainfall.yml) also exercises the report, downloads and blocked states in offline Chrome at 360 and 1120 px.

## Run the synthetic briefing

Use Python 3.10 or later. Everything runs offline with the standard library.

```sh
python weather.py synthetic.csv checkpoints.csv --stations pit east hill
python -m unittest -v
```

Read `excursions` to find the hill spike and `spells` for runs of like decisions. Their endpoints are observed checkpoints. The tool makes no claim about intervening conditions. For an example of missing coverage, add `--age 30`. Two readings expire at 14:01:00, so lap 2 becomes unresolved.

## Bring a permitted recording

Keep private inputs and reports under `local-data/`. The two example CSV headers are required in order. Use UTF-8 and whole-second timestamps with Z or a numeric offset. The report includes both file digests, the policy and the contributing observation times. Keep the original source, rights and acquisition date alongside your files. All bundled data is invented.

- Supply the full roster of 3–32 station IDs, including silent gauges. Feed rows may arrive out of order. A station can have only one reading per instant. Rates use mm/h or in/h with up to six decimal places. An empty rate explicitly clears the last observation. Cumulative rainfall and binary rain flags are incompatible.
- List checkpoints in time order with nondecreasing laps 1–200. At each checkpoint the latest observation at or before it counts for up to 60 seconds inclusive. Health counts refer to checkpoints, so one observation can contribute more than once.
- A strict majority of the roster must agree on rates at or above `--wet 0.2` mm/h or below it. Too few fresh votes give unknown. Enough votes without a majority give split. The median uses fresh rates only and requires quorum.
- The default `--tolerance 2` mm/h flags a single rate more than 2 from the median when the remaining rates span at most 2 and reach quorum. Repeated distinct outliers are sustained. A single observation needs separate in-band readings on both sides at conclusive checkpoints to qualify as isolated. Otherwise it stays a candidate. Local showers can resemble sensor faults. No votes are deleted.

## Try the strategy model

For a complete schedule starting on lap 1, any wet checkpoint makes that lap wet. A skipped lap, unknown or split blocks the entire scenario fragment. Check the last lap against your intended race length. The synthetic result is `{"laps":3,"wet":[[2,3]]}`. Copy the wet ranges into a matching length [race scenario](https://github.com/YukiShinobi/Race-strategy-simulator). This assumes rain implies a wet lap and ignores drainage and drying time. The [public strategy demo](https://yuki-motorsport-lab.vercel.app/#strategy) runs its own fixed 12-lap example.
