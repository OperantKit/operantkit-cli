# Options of `operantkit-py run`

:jp: [日本語版](../ja/options.md)

`operantkit-py` has two subcommands: `run` runs one session, and `run-boxes` runs one per operant box (see [Several boxes at once](run-boxes.md)). For `run`, `--schedule` accepts any [contingency-dsl](https://github.com/OperantKit/contingency-dsl) expression that [contingency-py](https://github.com/OperantKit/contingency-py) can run, for example `"FR 3"`, `"VI 60-s"`, or `"Conc(VI 30-s, VI 60-s, COD=2-s)"` (COD: changeover delay). Give exactly one of `--exit-reinforcers`, `--exit-time` and `--exit-trials`. `python -m operantkit_cli run ...` is the same command. `operantkit-py --version` prints the version of the command and of each of its packages.

| Flag | Default | Meaning |
|---|---|---|
| `--schedule DSL` | required | contingency-dsl expression |
| `--output PATH` | required unless `--dry-run` | Path of the OKL log to write |
| `--dry-run` | off | Print the expected session instead of running it (see [Previewing a session](dry-run.md)) |
| `--dry-run-reps N` | `20` | Number of virtual sessions behind `--dry-run` |
| `--exit-reinforcers N` | one of these three is required | Stop after N reinforcers |
| `--exit-time SECONDS` | | Stop after SECONDS of session time |
| `--exit-trials N` | | Stop after N trials (matching-to-sample and Go/NoGo; the other options are in [Trial-based and respondent procedures](trials.md)) |
| `--name NAME` | `session` | Session name written in the header |
| `--subject ID` | none | Subject, written in the header as `subject_id` |
| `--box NAME` | none | Name of the operant box, written in the header under `# meta:` as `box` |
| `--backend NAME` | `virtual` | `virtual` (simulated subject) or `serial` (a device on a serial port) |
| `--port DEVICE` | none | Serial port, for example `/dev/cu.usbmodem1` or `COM3`, or a pyserial URL (`--backend serial` only) |
| `--baud N` | `115200` | Baud rate of the serial port (`--backend serial` only) |
| `--share-port` | off | Run even if another program is reading `--port` (`--backend serial` only; see [One reader per port](serial.md#one-reader-per-port)) |
| `--reinforcer-port DEVICE` | same as `--port` | Port or pyserial URL that gets the reinforcer commands (`--backend serial` only; see [Two subjects, one feeder](serial.md#two-subjects-one-feeder)) |
| `--reinforcer-baud N` | same as `--baud` | Baud rate of `--reinforcer-port` |
| `--virtual-rate-hz HZ` | `1.0` | Response rate of the virtual subject (responses per second) |
| `--seed N` | `0` | Seed of the virtual subject's responding |
| `--reinforcer-duration SEC` | `0.5` | How long each reinforcer delivery lasts |
| `--poll-interval SEC` | `0.001` | Wait per idle step (a clock advance, or a sleep with `--backend serial`) |
| `--max-steps N` | derived | Upper limit on loop steps (see [Limitations](#limitations)) |
| `--max-duration SEC` | none | Optional limit on wall time |

## Concurrent schedules

Each component of `Conc(...)` gets its own operandum (the lever or key the subject responds on). With the virtual subject, each operandum has an independent responder seeded `--seed`, `--seed + 1`, and so on. With `--backend serial`, one device carries all of them (see [below](serial.md#concurrent-on-a-serial-port)).

## Reproducible VI, VR, and VT values

Variable values follow the Fleshler and Hoffman (1962) progression. `--seed` seeds only the subject; to fix the schedule values, seed them in the expression:

```bash
operantkit-py run --schedule $'@algorithm("fleshler-hoffman", n=12, seed=42)\nConc(VI 30-s, VI 60-s)' \
    --output conc.okl --exit-time 1800 --seed 0
```

The components receive seeds 42, 43, … in the order they are written.

When the expression gives no seed, the command draws one and writes it in the header as `schedule_seed`. Put that number in `@algorithm("fleshler-hoffman", seed=...)` before the same expression to get the same values again. The seed of the subject is in the header as `seed`, and the version of each package that took part as `version.<package>`.

## Exit status

| Status | Meaning |
|---|---|
| `0` | The session ended by its exit condition or `--max-duration`, also when a port was gone for some of it |
| `1` | Unhandled error; stderr names the diagnostic bundle (see [When the command fails](diagnostics.md)). Also when the session ended but part of the log could not be written; there is no bundle then |
| `2` | Refused before the session: an invalid option or schedule, a port that cannot be opened, or a schedule the device cannot decide |

## Limitations

- **The virtual subject does not learn.** It responds at a constant Poisson rate and does not change with reinforcement, so a virtual log shows what the schedule program delivers, not what an animal would do.
- **Step limit.** Each response and each reinforcer delivery is one loop step. With `--exit-time`, the default limit is set from the session time and the response rate, so the time limit ends the session. With `--exit-reinforcers`, the default limit is 1,000,000 steps, which stops a schedule that never delivers a reinforcer (for example `EXT`). A session that reaches the limit stops with `RuntimeError: drive: did not finish within N steps` (status `1`, with a diagnostic bundle) and leaves a partial log; give a larger `--max-steps N` if needed. With `--backend serial` every idle poll is also a step, so there is no default limit; the exit condition and `--max-duration` end the session (with a schedule that never delivers a reinforcer, such as `EXT`, and `--exit-reinforcers`, give `--max-duration`).
- **Fleshler–Hoffman only.** `@algorithm("arithmetic")` is rejected with an error.
- **Virtual times are simulated.** With `--backend virtual`, times in the log are session time on a simulated clock, not wall-clock time.

## Reference

Fleshler, M., & Hoffman, H. S. (1962). A progression for generating variable-interval schedules. *Journal of the Experimental Analysis of Behavior*, *5*(4), 529–530. https://doi.org/10.1901/jeab.1962.5-529
