# operantkit-cli

:jp: [日本語版 README](README.ja.md)

**Give it one line of schedule, and the session runs.** Before the first animal goes into the chamber, this command also tells you how many minutes it will take.

```bash
operantkit-py run --schedule "Alt(FR 20, FI 60-s)" --exit-reinforcers 40 --dry-run
#                                     median       min       max
# session length (s)                  817.30    766.75    870.00
# reinforcers                             40        40        40
# inter-reinforcer interval (s)        20.23     18.15     22.22
# model: VirtualSubject (Poisson responding at 1 Hz per operandum, constant; no learning), 20 runs, subject seeds 0-19
```

Reinforce after 20 responses or 60 s, whichever comes first, and stop after 40 reinforcers. With a subject that responds about once a second, that takes 13 to 14.5 minutes. The answer comes from 20 runs with a simulated subject.

- **No code to write.** You give the schedule, and when to stop.
- **No device needed to start.** A simulated subject responds, and a session of several minutes is over in about a second.
- **The same line in the real experiment.** To connect a chamber, add the name of its port.
- **Everything that happens is kept.** Each response and each reinforcer goes into the log as it occurs, so even if the session crashes you have the record up to that point.
- **Many boxes, one table.** Write which subject goes into which box, and they all run together.

```bash
pip install operantkit-cli
```

Python 3.11 or newer.

## Predict it, try it, run it for real

The schedule is written the same way all along. Only what you add after it changes.

| Stage | What you add |
|---|---|
| Predict how long it takes | `--dry-run` |
| Run it with a simulated subject and make a log | `--output session.txt` |
| Run it in the chamber | `--output session.txt --backend serial --port /dev/cu.usbmodem1` |

If the device is a microcontroller, it can make the reinforcement decisions itself. [Device on a serial port →](docs/en/serial.md)

## One event, one line

```bash
operantkit-py run --schedule "FI 60-s" --output fi60.txt --exit-reinforcers 5
tail -n 5 fi60.txt
# 303.2835146090036	reinforcer_start	5	1.0	-
# 303.2835146090036	state_change	RUNNING	REINFORCING
# 303.7835146090036	reinforcer_end	5	-
# 303.7835146090036	state_change	REINFORCING	RUNNING
# 303.7835146090036	state_change	RUNNING	FINISHED
```

From the left: the time in seconds, what happened, and the details. No special tool is needed to read it. The simulated subject has a fixed seed, so you get the same log when you run it again.

One more line turns it into a figure. [session-analyzer →](https://github.com/OperantKit/session-analyzer)

## When you have more boxes

Write the pairs of boxes and subjects in one file.

```toml
[defaults]
schedule = "VI 30-s"
exit_time = 1800

[[box]]
name = "box1"
subject = "R01"
port = "/dev/cu.usbmodem1"
output = "day01/R01.okl"

[[box]]
name = "box2"
subject = "R02"
port = "/dev/cu.usbmodem2"
output = "day01/R02.okl"
schedule = "FR 10"                 # this box only
```

`operantkit-py run-boxes boxes.toml` starts every box. If one stops, the others keep going. [Several boxes at once →](docs/en/run-boxes.md)

## Examples of options

| To do this | Write this |
|---|---|
| Run a concurrent schedule | `--schedule "Conc(VI 30-s, VI 60-s, COD=2-s)"` |
| Stop after 30 minutes | `--exit-time 1800` |
| Run 20 trials of matching-to-sample | `--schedule "MTS(comparisons=3, consequence=CRF, ITI=5-s)" --exit-trials 20` |
| Change how fast the simulated subject responds | `--virtual-rate-hz 2` |
| Let the device decide when to reinforce | `--decision device` |

VI, VR, and VT values are drawn anew on every run unless the expression fixes their seed. The log keeps the seed that was used, so the same values can be drawn again. [List of options, and how to fix the seed →](docs/en/options.md)

Go/NoGo and respondent conditioning procedures run too. [Trial-based and respondent procedures →](docs/en/trials.md)

## The same log as the Rust command

[operantkit](https://github.com/OperantKit/operantkit) runs the simulated sessions without Python. With the same expression and seeds, `operantkit-py` writes the same log, apart from the lines with the versions of the software. The tests compare them. Real devices, several boxes, and trials are only here.

## When you outgrow the command

`operantkit-py` joins the packages below. You can use the same parts from your own program.

| Step | Package |
|---|---|
| Read the expression | [contingency-dsl-py →](https://github.com/OperantKit/contingency-dsl-py) |
| Decide when to reinforce | [contingency-py →](https://github.com/OperantKit/contingency-py) |
| Run the session | [session-runner →](https://github.com/OperantKit/session-runner) |
| Talk to the device | [experiment-io →](https://github.com/OperantKit/experiment-io) |
| Write the log | [session-recorder →](https://github.com/OperantKit/session-recorder) |

## Good to know

- The simulated subject responds at a constant average rate and does not learn. It shows what the schedule delivers, not what an animal will do.
- On a serial port, all levers or keys of a concurrent schedule share one device. This was tried on simulated devices, not on a real board.
- The delay from a response to the reinforcer depends on your computer. Measure it before you rely on it. [Measured delays →](docs/en/run-boxes.md#limitations)

## When the command fails

A mistake in the schedule stops the command before the session, with one line that says where it is. An unexpected error leaves a file with the details. [How to read and report it →](docs/en/diagnostics.md)

## More

- [Previewing a session](docs/en/dry-run.md)
- [Log format](https://github.com/OperantKit/session-recorder/blob/main/docs/en/format.md)
- [Notes for AI coding agents](AGENTS.md)

To work on this package, run `pip install -e ".[test]"` and `pytest` in a clone.

MIT License. See [LICENSE](LICENSE).
