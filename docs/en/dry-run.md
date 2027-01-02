# Previewing a session (`--dry-run`)

:jp: [日本語版](../ja/dry-run.md)

`--dry-run` answers "how long will this session take, and how many reinforcers will it deliver?" before a subject runs on it. It runs the same session `--dry-run-reps` times (default 20) against the virtual subject, with subject seeds `--seed`, `--seed + 1`, …, prints a table, and exits. It opens no port and writes no file; `--output` is not needed and, if given, is ignored. `--dry-run` with `--backend serial` is refused with exit status 2.

```bash
operantkit-py run --schedule "FR 5" --exit-reinforcers 10 --dry-run
#                                     median       min       max
# session length (s)                   53.89     41.88     72.48
# reinforcers                             10        10        10
# inter-reinforcer interval (s)         4.98      3.76      6.86
# model: VirtualSubject (Poisson responding at 1 Hz per operandum, constant; no learning), 20 runs, subject seeds 0-19
```

## Reading the table

| Row | Meaning |
|---|---|
| `session length (s)` | Session time from start to the exit condition, including reinforcer deliveries (`--reinforcer-duration` each) |
| `reinforcers` | Reinforcers delivered per session |
| `inter-reinforcer interval (s)` | Of each session's median time between successive reinforcer onsets; sessions with fewer than 2 reinforcers are left out, and a line says how many |

The columns are the median, the minimum, and the maximum over the repetitions. With a concurrent schedule, each row is the total over all operanda; the response rate in the `model:` line applies to each operandum.

- **The range is not a guarantee.** With 20 repetitions, one new session falls inside the minimum–maximum about 19 times in 21 (90.5 %), when it is drawn the same way as the repetitions. Expect about 1 session in 10 to fall outside. Give a larger `--dry-run-reps` for a wider range.
- **Seed the schedule values.** Without `@algorithm("fleshler-hoffman", n=12, seed=N)`, the VI, VR, and VT values are drawn anew on every run, and the table ends with a `note:` line that says so. With a seeded schedule, the dry-run repetition with subject seed S and `operantkit-py run --backend virtual --seed S` give the same session length, reinforcers, and inter-reinforcer interval.
- **Sessions that do not finish.** A repetition that reaches the step limit is counted in a `did not finish: K of N runs` line and left out of the table. With `--exit-reinforcers` and no `--max-steps`, the limit is 100,000 steps per repetition, a tenth of a real run's, so a schedule that never delivers a reinforcer (for example `EXT`) is reported in seconds. The exit status is 2 when no repetition finished, and 0 otherwise.
- **The subject is a model.** The virtual subject responds at a constant Poisson rate (`--virtual-rate-hz`, default 1 response per second per operandum) and does not learn: its rate does not change with reinforcement, extinction, or the schedule. An animal's rate changes during a session and differs between schedules, so the table shows what the schedule program delivers at that rate, not what a subject will do. Set `--virtual-rate-hz` to the rate you expect. With a ratio schedule and `--exit-reinforcers`, the session length, less the reinforcer deliveries, is inversely proportional to the rate; with an interval schedule and `--exit-time`, it hardly changes.
