> **Portfolio review — 28 December 2026:** The review keeps measurement and receipt times apart. Its lap 6 vote changes dry → wet → dry → wet, and a stable majority of final versions is only present after seven seconds. Replay late corrections before interpreting an apparent weather crossover. Implementation review: [#1](https://github.com/YukiShinobi/f1-20261221-19-weather-feed-consensus/pull/1). GitHub Actions passed for the reviewed heads at the time of this documentation update. Review changes are not part of the default branch until integrated.

# Circuit rainfall consensus

At 14:00:30 the hill station reports **12.7 mm/h**. The other two still read zero. Half a minute later the hill gauge returns to zero. Rain reaches a majority of stations on lap 2.

![Three stations with a single high reading on lap 1 and agreement on lap 2](rain.svg)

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
