# Timing database lock rehearsal

In this synthetic race timing trace, an index migration holds the write lane from 12 to 32 ms. Two writes miss their deadlines. A third arrives after the migration is over but still waits 9 ms behind earlier writes. Moving the migration to 70 ms avoids the two misses in this recorded workload.

```sh
python3 rehearse.py synthetic.json --move lap-time-index --to-ms 10 --to-ms 45 --to-ms 70
python3 -m unittest -v
```

Exit 1 means at least one write missed its deadline with the original lock intervals. The output still ranks candidate times. Exit 0 means the original lock schedule meets the deadlines in the supplied trace. Exit 2 means invalid input.

## Replay a permitted trace

The JSON input records planned or observed exclusive lock intervals `[start_ms, end_ms)` and timing writes with `arrival_ms`, uncontended `service_ms` and a `budget_ms` from arrival to completion. All values use one relative millisecond clock. Give each write and migration a unique ID within its list. Use a separate race trace for each database writer lane. Keep private traces in `local-data/`.

The model admits writes in arrival order, using file order to break ties. A write starts only if its whole service interval fits before the next reserved lock. The no-migration replay identifies writes that already miss a budget without migration. A write can inherit extra latency even when no lock directly blocks it. Counterfactuals keep the same migration duration and write workload, reject overlapping lock windows, then rank by fewest total misses, smallest worst added latency and earliest start.

The portfolio's [Race data API](https://github.com/YukiShinobi/Race-data-API-and-database) stores lap times in SQLite. This independent, AI-assisted student project exercises an offline model of one serialized write lane. It opens no database and applies no schema change. It assumes reserved lock windows, measured or synthetic service durations and a stationary workload. Candidate results only cover writes present in the trace. Compare with another rehearsal window before treating a quiet slot as dependable.

In a walkthrough, show the final write's added latency with no direct lock, then show why the 45 ms relocation is rejected. The tests compare the event-based calculation with an independent millisecond-by-millisecond replay on 250 synthetic schedules.
