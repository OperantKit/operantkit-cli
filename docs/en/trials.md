# Trial-based and respondent procedures

:jp: [日本語版](../ja/trials.md)

`operantkit-py run` also runs matching-to-sample, Go/NoGo, and the respondent (CS–US) procedures of [contingency-dsl](https://github.com/OperantKit/contingency-dsl). Every trial and every stimulus presentation is written to the log with its time.

## Matching-to-sample and Go/NoGo

Twenty matching trials with three comparisons and a subject that is correct on 80 % of them:

```bash
operantkit-py run --schedule "MTS(comparisons=3, consequence=CRF, ITI=5-s)" \
    --output mts.okl --exit-trials 20 --virtual-accuracy 0.8
grep trial_end mts.okl | head -n 3
```

The columns after the time are the trial, whether it was correct, the outcome as contingency-py names it, and the comparison chosen. `trial_start` says which comparison was the correct one, or whether the trial was `go` or `nogo`.

Go/NoGo is the same with another expression:

```bash
operantkit-py run --schedule "GoNoGo(responseWindow=5s, consequence=CRF, ITI=10s)" \
    --output gonogo.okl --exit-reinforcers 3
```

- **The subject.** `TrialSubject` of experiment-io is correct on each trial with probability `--virtual-accuracy` (default 1), independently of the other trials. On an error in matching it chooses one of the other comparisons, each equally likely; in Go/NoGo it withholds on a Go trial or responds on a NoGo trial. It does not learn. The latency is exponential with rate `--virtual-rate-hz`, cut at the end of the choice.
- **The end.** `--exit-trials N` ends the session with the N-th trial, after its reinforcer. `--exit-reinforcers` and `--exit-time` work as with other schedules. A subject with accuracy 0 earns no reinforcer, so give it `--exit-trials` or `--exit-time`.
- **The ITI** runs from the end of the trial and includes the reinforcer. A `--reinforcer-duration` longer than the ITI is refused, because the next trial would begin during it.
- **The same log again.** The correct comparison and the order of Go and NoGo trials are drawn by the schedule. Seed them with `@algorithm("fleshler-hoffman", seed=N)` on a line before the expression, and the subject with `--seed`.
- **Previewing.** `--dry-run` adds the rows `trials` and `correct trials`.
- **Not run.** `MTS` with a `delay` is refused: the expression does not say when the sample goes off. An `MTS` inside another schedule, such as `Mult(...)`, is refused too, because its choices would not reach the comparisons.

## Respondent procedures

Ten trials of delay conditioning, 60 s apart:

```bash
operantkit-py run --schedule "Pair.ForwardDelay(tone, food, isi=10-s, cs_duration=10-s)" \
    --output delay.okl --trials 10 --iti 60
grep -v '^#' delay.okl | head -n 7
# 0.0	state_change	IDLE	RUNNING
# 60.0	trial_start	1	-
# 60.0	stimulus_on	tone
# 70.0	stimulus_off	tone
# 70.0	stimulus_on	food
# 70.5	stimulus_off	food
# 70.5	trial_end	1	-	-	-
```

The times within a trial come from the expression, through `contingency.respondent.expand`. What the expression leaves open is given by an option. A value that is needed and missing stops the command before the log is created, and the error names the option:

| Option | Meaning |
|---|---|
| `--trials N` | Number of trials. `Contingency`, `TrulyRandom`, `ExplicitlyUnpaired` and `Differential` run N of each of their two kinds |
| `--iti SECONDS` | Time before each trial, the first one included, from the end of the previous one |
| `--cs-duration SECONDS` | Duration of the CS where the expression gives none, for example `Extinction(tone)`. In `Contingency` and `TrulyRandom` also the length of the periods without a CS |
| `--us-onset SECONDS` | Time from the start of the trial to the US, in `Contingency`, `TrulyRandom` and `Differential` |
| `--cs NAME`, `--us NAME` | Names of the stimuli in `Contingency(p, q)`, which has none; `--us` also in `Differential(positive, negative)` |
| `--reinforcer-duration SECONDS` | Duration of the US (default 0.5) |
| `--seed N` | Seed of the draws in `Contingency`, `TrulyRandom` and a random `ITI` (default 0) |

An option that the expression already fixes is refused, so that the log cannot differ from what was typed. The header says which stimulus is the CS and which the US.

```bash
operantkit-py run --schedule "Extinction(tone)" \
    --output extinction.okl --trials 20 --iti 60 --cs-duration 10
operantkit-py run --schedule "Contingency(0.8, 0.2)" --dry-run \
    --trials 20 --iti 0 --cs-duration 120 --us-onset 60 --cs tone --us shock
```

- **No subject.** The session is a timetable of stimuli. No conditioned or unconditioned response is simulated, and the log has no `response` lines.
- **The end.** The session ends with its last trial; the `--exit-*` options are refused.
- **Covered.** The fourteen Tier A procedures. Procedures of several phases or stages, such as `Renewal`, are not.

## On a device

`--backend serial` is refused for everything on this page: the serial protocol has no command to present a stimulus.
