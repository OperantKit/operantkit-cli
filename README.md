# operantkit-cli

:jp: [日本語版 README](README.ja.md)

`operant run` runs one session of a reinforcement schedule against a simulated subject and writes every event to a plain-text log, without writing any code. It is the command-line entry point of [OperantKit](https://github.com/OperantKit): it parses the schedule with contingency-dsl-py, runs it with contingency-py, experiment-core, session-runner, and experiment-io, and writes the log with session-recorder.

- **One expression in, one log out.** `--schedule "Conc(VI30s, VI60s, COD=2s)"` is the whole procedure.
- **Seconds, not hours.** Session time is simulated, and the same seeds write the same log byte for byte.
- **Mistakes stop before the session.** An invalid schedule prints one error line and writes no log.

Use it to see what a schedule program actually delivers before an animal runs on it, to make example data for teaching, or to feed an analysis pipeline with a log of known content.

## Installation


Python 3.11 or newer. Install from PyPI. The OperantKit packages it needs are installed with it:

```bash
pip install operantkit-cli
```

Without Python, the command `operant-rs` of [experiment-core-rs](https://github.com/OperantKit/experiment-core-rs#run-a-session-without-python) runs a schedule expression on the same virtual subject and writes the same log.

No third-party library is needed.

## Example

Run a fixed-interval (FI) 30-s schedule against the built-in virtual subject until 5 reinforcers are delivered:

```bash
operant run --schedule "FI30s" --output fi30.okl --exit-reinforcers 5
grep -v '^#' fi30.okl | cut -f2 | sort | uniq -c
#    5 reinforcer_end
#    5 reinforcer_start
#  132 response
#   12 state_change
tail -n 1 fi30.okl
# 154.56400194973696	state_change	RUNNING	FINISHED
```

The 155-s session takes well under a second of wall time, and running it again writes an identical file. `fi30.okl` is an OKL (OperantKit Log) file: a header that records the schedule expression and the columns of each event type, then one tab-separated line per event.

```
# OKL v1
# session_name = "session"
# clock_type = "ManualClock"
# session_start = 0.0
# meta:
#   dsl = "FI30s"
# events:
#   response          : id:int operandum:int?
#   reinforcer_start  : id:int potency:float operandum:int?
...
# ---
0.0	state_change	IDLE	RUNNING
1.8606071110652234	response	1	-
```

To plot or analyze the log, use [session-analyzer](https://github.com/OperantKit/session-analyzer).

## Usage

`operant` has two subcommands: `run` runs one session, and `run-boxes` runs one per operant box (see [Several boxes at once](#several-boxes-at-once-run-boxes)). For `run`, `--schedule` accepts any [contingency-dsl](https://github.com/OperantKit/contingency-dsl) expression that [contingency-py](https://github.com/OperantKit/contingency-py) can run, for example `"FR3"`, `"VI60s"`, or `"Conc(VI30s, VI60s, COD=2s)"` (COD: changeover delay). Give exactly one of `--exit-reinforcers`, `--exit-time` and `--exit-trials`. `python -m operantkit_cli run ...` is the same command.

| Flag | Default | Meaning |
|---|---|---|
| `--schedule DSL` | required | contingency-dsl expression |
| `--output PATH` | required unless `--dry-run` | Path of the OKL log to write |
| `--dry-run` | off | Print the expected session instead of running it (see [Previewing a session](#previewing-a-session---dry-run)) |
| `--dry-run-reps N` | `20` | Number of virtual sessions behind `--dry-run` |
| `--exit-reinforcers N` | one of these three is required | Stop after N reinforcers |
| `--exit-time SECONDS` | | Stop after SECONDS of session time |
| `--exit-trials N` | | Stop after N trials (matching-to-sample and Go/NoGo) |
| `--name NAME` | `session` | Session name written in the header |
| `--subject ID` | none | Subject, written in the header as `subject_id` |
| `--box NAME` | none | Name of the operant box, written in the header under `# meta:` as `box` |
| `--backend NAME` | `virtual` | `virtual` (simulated subject) or `serial` (a device on a serial port) |
| `--port DEVICE` | none | Serial port, for example `/dev/cu.usbmodem1` or `COM3`, or a pyserial URL (`--backend serial` only) |
| `--baud N` | `115200` | Baud rate of the serial port (`--backend serial` only) |
| `--share-port` | off | Run even if another program is reading `--port` (`--backend serial` only; see "One reader per port") |
| `--reinforcer-port DEVICE` | same as `--port` | Port or pyserial URL that gets the reinforcer commands (`--backend serial` only; see "Two subjects, one feeder") |
| `--reinforcer-baud N` | same as `--baud` | Baud rate of `--reinforcer-port` |
| `--virtual-rate-hz HZ` | `1.0` | Response rate of the virtual subject (responses per second) |
| `--seed N` | `0` | Seed of the virtual subject's responding |
| `--reinforcer-duration SEC` | `0.5` | How long each reinforcer delivery lasts |
| `--poll-interval SEC` | `0.001` | Wait per idle step (a clock advance, or a sleep with `--backend serial`) |
| `--max-steps N` | derived | Upper limit on loop steps (see Limitations) |
| `--max-duration SEC` | none | Optional limit on wall time |

**Matching-to-sample, Go/NoGo and respondent procedures.** `MTS(...)`, `GoNoGo(...)` and CS–US procedures such as `Pair.ForwardDelay(...)` run too, with every trial and stimulus in the log. Their options and examples are in [Trial-based and respondent procedures](docs/en/trials.md).

**Concurrent schedules.** Each component of `Conc(...)` gets its own operandum (the lever or key the subject responds on). With the virtual subject, each operandum has an independent responder seeded `--seed`, `--seed + 1`, and so on. With `--backend serial`, one device carries all of them (see [below](#concurrent-on-a-serial-port)).

**Reproducible VI, VR, and VT values.** Variable values follow the Fleshler and Hoffman (1962) progression. `--seed` seeds only the subject; to fix the schedule values, seed them in the expression:

```bash
operant run --schedule $'@algorithm("fleshler-hoffman", n=12, seed=42)\nConc(VI30s, VI60s)' \
    --output conc.okl --exit-time 1800 --seed 0
```

The components receive seeds 42, 43, … in the order they are written.

**A device on a serial port.** `--backend serial --port DEVICE` takes responses from a device (for example a microcontroller wired to a lever and a feeder) instead of the virtual subject, on the computer's monotonic clock. It needs pyserial (`pip install pyserial`). The device speaks the [experiment-io](https://github.com/OperantKit/experiment-io) serial format, one JSON object per line:

```text
device -> computer   {"op": 0, "ts": 12.345, "kind": "response"}
computer -> device   {"cmd": "reinforcer", "op": 0, "duration": 0.5}
```

```bash
operant run --backend serial --port /dev/cu.usbmodem1 --schedule "CRF" \
    --output crf.okl --exit-reinforcers 20
```

<a id="concurrent-on-a-serial-port"></a>
With a concurrent schedule, `op` says which operandum: 0 for the first component of `Conc(...)`, 1 for the second, and so on. The device puts the number in each response, and gets it back in the command for the reinforcer of that component. All operanda are on `--port`, and all commands go to that port or to `--reinforcer-port`. A response whose `op` belongs to no component is not recorded; stderr says so once for each such `op`.

```bash
operant run --backend serial --port /dev/cu.usbmodem1 --schedule "Conc(VI30s, VI60s, COD=2s)" \
    --output conc.okl --exit-time 1800
```

Lines that arrived before the session starts are discarded. Session times are the computer's receipt times; the device's `ts` is written in the `device_time` column of `response`, as a record only. The header has `clock_type = "monotonic"` (`"perf_counter"` where `time.monotonic` is coarser than 1 ms, as on Windows with Python 3.11), `backend = "serial"`, and `session_start` (the clock reading at the start; event times are on the same clock, so subtract it for times from the session start). Commands that a particular device needs before or after a session (for example to start or stop it) are not sent.

This is `--decision host` (the default): this process decides the contingency, and the header says `decision = "host"`. With `--decision device`, the device on `--port` decides it: the command sends `load` and `start`, records the device's events, and stops after `--exit-reinforcers` reinforcers (required). The header then has `decision = "device"`, `clock_type = "device"`, `device_firmware`, and `session_start` = the device's `ts` at `started`; every line carries the device's `ts` (after a restart of the device, see [below](#on-a-device-that-decides)). A schedule the device cannot decide (a compound schedule, or a random one without `@algorithm("fleshler-hoffman", seed=N)`) is refused with exit status 2 before the log is created and before `start` is sent; the message says to run it with `--decision host`. `--decision` with `--backend virtual` is also exit status 2.

```bash
operant run --backend serial --port /dev/cu.usbmodem1 --schedule "CRF" \
    --output crf.okl --exit-reinforcers 20 --decision device
```

**One reader per port.** Two programs that read responses from the same port each get only part of them. `operant run` therefore refuses, with exit status 2, a `--port` that another `operant run` is reading. If you need it anyway, `--share-port` runs the session, and the header says `shared_port = true`; the log of the session that was there first does not. Sending reinforcer commands to a port that another session reads is not affected. A program that does not lock the port, such as a serial monitor, is not noticed. On Windows a serial port opens for one program at a time, whatever the options.

**Two subjects, one feeder.** `--reinforcer-port DEVICE` sends the reinforcer commands to another device than the one the responses come from. Several sessions can name the same feeder, so two subjects can respond on two devices, each on its own schedule, and be fed by one:

```bash
operant run --backend serial --port /dev/cu.lever1 --reinforcer-port /dev/cu.feeder \
    --schedule "VI30s" --output subject1.okl --exit-time 1800 &
operant run --backend serial --port /dev/cu.lever2 --reinforcer-port /dev/cu.feeder \
    --schedule "FR10" --output subject2.okl --exit-time 1800 &
wait
```

- **Each log holds its own session only.** The food that the other session's commands delivered is not in the log, although both subjects may have had access to it. Keep the logs of the sessions together; their times are on the same clock when they ran on the same computer. The header says `reinforcer_port`.
- **The contingencies are independent.** Neither session knows the other's responses, so "food when both respond" cannot be written this way. A session does not pause while the other's reinforcer is out.
- **Overlapping commands are the feeder's to handle.** Every command is sent, also when two arrive almost together. Whether that gives two deliveries, one longer one, or one is decided by the feeder; try it before an experiment.
- **The port is only written to.** Lines the feeder sends are not used. Opening a serial port discards the lines waiting on it, so if the feeder is also the response device of another session, start both sessions before the subjects respond. Give every session the same rate for a shared serial port (`--reinforcer-baud`, by default that of `--baud`).
- **On the network.** Both port options also take a [pyserial URL](https://pyserial.readthedocs.io/en/latest/url_handlers.html), for example `--reinforcer-port socket://feeder.local:7000`. On Windows, pyserial opens a serial port for one program at a time, so sharing needs this: a feeder, or a bridge in front of it, that accepts one connection per session and keeps both directions of it open; one that closes its sending side counts as lost.
- **Boards that restart when their port is opened.** Opening a serial port raises its DTR line, and boards such as the Arduino Uno restart on that; commands sent while the board starts are lost. On Linux the line stays up while any program has the port open, so a second session should not restart the feeder. This was read in the source of pyserial and Linux, not tried with a real board. If your feeder restarts, disable its [auto-reset](https://playground.arduino.cc/Main/DisablingAutoResetOnSerialConnection/) (for the Uno, a 10 µF capacitor between RESET and GND) or connect it over the network.

`--reinforcer-port` with `--decision device` is refused with exit status 2, because there the device on `--port` delivers the reinforcers itself.

<a id="when-the-port-fails"></a>
**When the port to the device fails.** The session goes on. Its clock, the time-based schedules and the exit condition are not affected, and the command tries to open the same port again every 0.5 s, without a limit. When it succeeds, responses are recorded and reinforcers are sent as before. The log says what happened, one line each time, written at once:

| Line | Meaning |
|---|---|
| `apparatus_disconnected` | The port failed: the time, the last device time that arrived, and the error |
| `apparatus_reconnected` | The port is open again: the time and how many seconds it was gone |
| `apparatus_resumed` | The first response after that (with `--decision device`, the first line of any kind): the device's time, and whether its clock had started again (the device restarted) |
| `reinforcer_undelivered` | A reinforcer whose command was not sent. It is not sent later, and it counts toward `--exit-reinforcers` |

Responses made while the port was gone are not in the log, so leave that time out of a response rate. The [format reference](https://github.com/OperantKit/session-recorder/blob/main/docs/en/format.md) explains the columns and how to read such a log. At the end, stderr says how often and for how long each port was gone.

- **With `--reinforcer-port`,** only the port that failed is opened again; the other one goes on. A lost feeder is noticed at the next reinforcer command, not before. A network feeder that vanishes without closing its connection (power or cable lost) is noticed only when the operating system gives up on it; until then the log shows deliveries that did not happen.
- **Give `--max-duration` with `--exit-reinforcers`.** Without responses there are no reinforcers, so while the device stays away such a session does not end. A port that stays open and silent is not taken for a failure, because it looks like a subject that does not respond.
- **The port name must stay the same.** If the operating system gives the device another name when it is plugged in again, the command does not find it.

<a id="on-a-device-that-decides"></a>
**With `--decision device`** the session goes on in the same way, and also when the device itself restarts or stops:

- **After an outage** the command only reads. It does not send `load`, `start` or `stop`, so a device that kept running is not disturbed. If the device reached `--exit-reinforcers` while the port was gone, the session ends; those last reinforcers are not in the log, and stderr says that the device may have delivered more than the log has.
- **A device that stopped early or restarted** is waited for, and the schedule is not loaded again. When you start the device, its events go on in the same log. The reinforcers before and after count together.
- **States.** `state_change` lines say when the session started (`IDLE` to `RUNNING`), when the device's run stopped before the target and began again (`RUNNING` to `PAUSED` and back), and when the session was over (`FINISHED`). A device that restarts says nothing about it, so there is no `PAUSED` line then.
- **Times.** If the device's clock started again, the timestamps go on by the clock of this computer up to the first line, and from there by the device's clock plus a constant. That constant is the `apparatus_resumed` line's timestamp minus its `device_time`, and `response` lines then have the device's own time in `device_time`. An `apparatus_resumed` line without an outage before it means that the device restarted while the port stayed open. The `apparatus_disconnected` line has the last device time that arrived.
- **What is not known.** `lost_lines` is `-` when the number of lost lines cannot be told, and then neither can the number of lost reinforcers.
- **Give `--max-duration`** here too. A device that restarted and is never started again keeps the session open, and so does one that finished during the outage but leaves reinforcers out of its `report`, for example those of FT.
- If the port fails before the device has answered `started`, there is no session yet: no log is written and the exit status is `2`.

**When the disk is slow or full.** With `--backend serial`, another thread writes the log, so a busy disk delays neither the responses nor the reinforcers. If the log cannot be written, stderr says so at once, the session goes on, and the lines are kept in memory and written as soon as that is possible. At the end the command tries for 5 more seconds; if lines are still missing, it says how many and exits with status `1`. If the process is killed or the computer goes down, the lines that were not written yet are lost: normally the last few milliseconds, more while the disk is busy or full.

**Exit status.**

| Status | Meaning |
|---|---|
| `0` | The session ended by its exit condition or `--max-duration`, also when a port was gone for some of it |
| `1` | Unhandled error; stderr names the diagnostic bundle (see [When the command fails](#when-the-command-fails)). Also when the session ended but part of the log could not be written; there is no bundle then |
| `2` | Refused before the session: an invalid option or schedule, a port that cannot be opened, or a schedule the device cannot decide |

## Several boxes at once (`run-boxes`)

`operant run-boxes TABLE` runs one session per operant box, all at once, from a table that says which subject is in which box. The table is a [TOML](https://toml.io) file. For example, `boxes.toml`:

```toml
[defaults]                        # for every box that does not say otherwise
schedule = "VI30s"
exit_time = 1800
reinforcer_duration = 3.0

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
schedule = "FR10"                 # this box only
```

```bash
operant run-boxes boxes.toml
# 09:30:02	box1	R01	running	pid 4101, log day01/R01.okl
# 09:30:02	box2	R02	running	pid 4102, log day01/R02.okl
# 10:00:02	box1	R01	finished	log day01/R01.okl
# 10:00:02	box2	R02	finished	log day01/R02.okl
```

To try it without a device, replace each `port` line with `backend = "virtual"`.

| Key | Meaning |
|---|---|
| `name`, `subject`, `output` | Required in every `[[box]]`. Written in the log as `box` (under `# meta:`) and `subject_id`; `output` is the log |
| `schedule` or `schedule_file` | The contingency-dsl expression, or a text file that contains it |
| `port` or `backend` | `port` alone means `backend = "serial"`; with neither, the subject is virtual |
| `share_port` | `true` to let several boxes read the same `port` (see below) |
| `session_name` | `--name` of `operant run` |
| `baud`, `reinforcer_port`, `reinforcer_baud`, `decision`, `exit_reinforcers`, `exit_time`, `reinforcer_duration`, `max_duration`, `max_steps`, `poll_interval`, `virtual_rate_hz`, `seed` | The option of `operant run` with the same name |

`[defaults]` takes every key except `name`, `subject`, and `output`. Paths are relative to the directory of the table.

- **All or none at the start.** Every box is checked, and its ports are opened, before any session starts. If one box is wrong, no box starts and no log is written; stderr names every wrong box. (A device with `decision = "device"` can still refuse its schedule after the start; that box then ends with `error`.) An `output` that exists already is refused, so give new paths for each day.
- **Independent afterwards.** Each box is an `operant run` process of its own. A box that fails does not stop the others, and the boxes go on to their end if `run-boxes` itself is killed or its terminal is closed. The sessions start one after the other without waiting, but not at the same instant; each log has its own `session_start`.
- **States.** One tab-separated line per change: time, box, subject, state, details. The states are `running`, `disconnected`, `reconnected`, `log-failing`, `log-recovered`, `finished`, `error`, and `interrupted`. `log-failing` means that the log cannot be written for now (see "When the disk is slow or full"); on Windows it is not shown. What a failed box said goes to stderr with its name.
- **A port that fails.** The box goes on to its exit condition and tries to open the port again, as `operant run` does (see [When the port to the device fails](#when-the-port-fails)). `run-boxes` prints `disconnected` when the port is gone and `reconnected` when it is open again, with the port and how long it was gone:

  ```text
  09:41:10	box1	R01	disconnected	/dev/cu.usbmodem1: trying to open it again
  09:41:13	box1	R01	reconnected	/dev/cu.usbmodem1: gone for 2.5 s
  ```

  These lines are read from the log of the box, so nothing is lost if nobody watches the screen. A box with `exit_reinforcers` needs `max_duration` too, or it does not end while its device stays away.
- **Stopping.** Ctrl-C ends every box, and their logs stop where they were. To end one box only, use `kill -INT` with its `pid`.
- **One feeder for several boxes.** Give them the same `reinforcer_port`, at one baud rate (see "Two subjects, one feeder").
- **Exit status.** `0`: every box finished, also when a port was gone for some of the time. `1`: a box ended with an error. `2`: no box was started. `130`: Ctrl-C.

A box that is not in the table can still be run by hand with `operant run` at the same time.

## Previewing a session (`--dry-run`)

`--dry-run` answers "how long will this session take, and how many reinforcers will it deliver?" before a subject runs on it. It runs the same session `--dry-run-reps` times (default 20) against the virtual subject, with subject seeds `--seed`, `--seed + 1`, …, prints a table, and exits. It opens no port and writes no file; `--output` is not needed and, if given, is ignored. `--dry-run` with `--backend serial` is refused with exit status 2.

```bash
operant run --schedule "FR5" --exit-reinforcers 10 --dry-run
#                                     median       min       max
# session length (s)                   53.89     41.88     72.48
# reinforcers                             10        10        10
# inter-reinforcer interval (s)         4.98      3.76      6.86
# model: VirtualSubject (Poisson responding at 1 Hz per operandum, constant; no learning), 20 runs, subject seeds 0-19
```

**Reading the table.**

| Row | Meaning |
|---|---|
| `session length (s)` | Session time from start to the exit condition, including reinforcer deliveries (`--reinforcer-duration` each) |
| `reinforcers` | Reinforcers delivered per session |
| `inter-reinforcer interval (s)` | Of each session's median time between successive reinforcer onsets; sessions with fewer than 2 reinforcers are left out, and a line says how many |

The columns are the median, the minimum, and the maximum over the repetitions. With a concurrent schedule, each row is the total over all operanda; the response rate in the `model:` line applies to each operandum.

- **The range is not a guarantee.** With 20 repetitions, one new session falls inside the minimum–maximum about 19 times in 21 (90.5 %), when it is drawn the same way as the repetitions. Expect about 1 session in 10 to fall outside. Give a larger `--dry-run-reps` for a wider range.
- **Seed the schedule values.** Without `@algorithm("fleshler-hoffman", n=12, seed=N)`, the VI, VR, and VT values are drawn anew on every run, and the table ends with a `note:` line that says so. With a seeded schedule, the dry-run repetition with subject seed S and `operant run --backend virtual --seed S` give the same session length, reinforcers, and inter-reinforcer interval.
- **Sessions that do not finish.** A repetition that reaches the step limit is counted in a `did not finish: K of N runs` line and left out of the table. With `--exit-reinforcers` and no `--max-steps`, the limit is 100,000 steps per repetition, a tenth of a real run's, so a schedule that never delivers a reinforcer (for example `EXT`) is reported in seconds. The exit status is 2 when no repetition finished, and 0 otherwise.
- **The subject is a model.** The virtual subject responds at a constant Poisson rate (`--virtual-rate-hz`, default 1 response per second per operandum) and does not learn: its rate does not change with reinforcement, extinction, or the schedule. An animal's rate changes during a session and differs between schedules, so the table shows what the schedule program delivers at that rate, not what a subject will do. Set `--virtual-rate-hz` to the rate you expect. With a ratio schedule and `--exit-reinforcers`, the session length, less the reinforcer deliveries, is inversely proportional to the rate; with an interval schedule and `--exit-time`, it hardly changes.

## When the command fails

An error that `operant` does not handle ends the command with status `1`. stderr gets two lines, and the details, including the Python traceback, go to one JSON file, the diagnostic bundle:

```text
operant: internal error: RuntimeError: drive: did not finish within 3 steps
operant: diagnostic bundle: ~/.operantkit/crash/20261125T134706Z-32644.json
```

The events written before the failure stay in the log at `--output`. No bundle is written for status `2`, for Ctrl-C, for an error while Python imports the packages, or when Python code calls `operantkit_cli.cli.main([...])`.

With `run-boxes`, each box that fails this way writes a bundle of its own. The two lines on stderr then name the box, and the bundle holds the `operant run` command of that box.

**Where it is written.** `~/.operantkit/crash/<UTC time>-<process ID>.json`, or the directory in the environment variable `OPERANTKIT_CRASH_DIR`. If that directory cannot be written, the bundle goes to `operantkit-crash/` in the temporary directory; if that fails too, the traceback is printed on stderr instead. Bundles are never sent anywhere and never deleted by the command.

**What it contains.**

| Key | Content |
|---|---|
| `bundle_format` | Version of this format (`1`) |
| `created_utc` | When the bundle was written (UTC) |
| `exception` | Type, message, and traceback lines |
| `python` | Version, implementation, and path of the interpreter |
| `platform` | Operating system and machine type |
| `packages` | Versions of operantkit-cli, its dependencies, and related packages (`null` if not installed) |
| `argv` | The command as given, including the schedule, the output path, `--name`, `--subject`, `--box`, and `--port` |
| `cwd` | The directory the command ran in |

The log is not included, and neither are environment variables.

**Personal information.** The home directory is written as `~`, and the file can be read only by your account (on Windows, the permissions of the directory apply). Everything else is kept as it is. Read the file before you share it, and look for names or codes of people and animals in `--name` and `--subject`, in annotations in the schedule, in the exception message, and in paths outside the home directory (for example a lab's shared drive).

**Reporting a problem.** Issues are public.

1. Open the file named on stderr, and replace what should not be public (for example with `REDACTED`).
2. Open a [new issue](https://github.com/OperantKit/operantkit-cli/issues/new), and write what you ran and what you expected.
3. Paste the contents of the file into a code block that starts with ```` ```json ````.
4. If the failure also happens with `--backend virtual`, say so and give that command; it can be rerun without your device. Do not attach a subject's log.

## Limitations

- **The virtual subject does not learn.** It responds at a constant Poisson rate and does not change with reinforcement, so a virtual log shows what the schedule program delivers, not what an animal would do.
- **Serial: one port for all operanda.** With a concurrent schedule, the responses of every operandum come from `--port`; operanda on separate ports cannot be combined into one session. `--decision device` does not take concurrent schedules. This was tried on simulated devices, not with a real board that has two operanda. The hardware-in-the-loop backend of experiment-io cannot be selected from this command.
- **Delay with several boxes.** With the default `--decision host`, all boxes share the computer, so the delay from a response to the reinforcer command can grow with their number. Measured with `run-boxes` on pseudo-terminals (`CRF`, 10-minute sessions, three runs each, 8-core Apple M1, macOS, Python 3.11, other programs running with a load average of 1.6 to 4.4):

  | Boxes | Responses | Median | 99th percentile (each run) | Longest |
  |---|---|---|---|---|
  | 1 | 5,018 | 2.8 ms | 4.20 ms (4.19, 4.14, 4.24) | 15.7 ms |
  | 8 | 40,278 | 1.9 ms | 4.18 ms (4.17, 2.48, 4.33) | 33.7 ms |

  The 99th percentile with 8 boxes was 0.02 ms lower than with one, which is less than the runs differ among themselves: no effect of 8 boxes was seen. The tail was longer in earlier runs, one per number of boxes, at a load average of 4 to 7: the 99th percentile was 15 ms with one box and 10 ms with 8; with 16 boxes it was 18 ms, and 0.21 % of the delays were longer than 100 ms. These times do not include USB, the device's firmware, or the feeder, and no real device, other schedule, or longer session was measured. Measure on your own computer before you rely on a delay.
- **Several boxes and real USB devices.** That one box can lose its port and get it back while seven others run was tried on pseudo-terminals, not by pulling the cable of a real device.
- **Step limit.** Each response and each reinforcer delivery is one loop step. With `--exit-time`, the default limit is set from the session time and the response rate, so the time limit ends the session. With `--exit-reinforcers`, the default limit is 1,000,000 steps, which stops a schedule that never delivers a reinforcer (for example `EXT`). A session that reaches the limit stops with `RuntimeError: drive: did not finish within N steps` (status `1`, with a diagnostic bundle) and leaves a partial log; give a larger `--max-steps N` if needed. With `--backend serial` every idle poll is also a step, so there is no default limit; the exit condition and `--max-duration` end the session (with a schedule that never delivers a reinforcer, such as `EXT`, and `--exit-reinforcers`, give `--max-duration`).
- **Fleshler–Hoffman only.** `@algorithm("arithmetic")` is rejected with an error.
- **Virtual times are simulated.** With `--backend virtual`, times in the log are session time on a simulated clock, not wall-clock time.

If you are setting this command up for an AI coding assistant, see [AGENTS.md](AGENTS.md).

## Development

From a clone of this repository:

```bash
pip install -e ".[test]"
pytest
```

`tests/test_readme_examples.py` runs the example in both READMEs and checks the counts and the last line shown there.

## References

Fleshler, M., & Hoffman, H. S. (1962). A progression for generating variable-interval schedules. *Journal of the Experimental Analysis of Behavior*, *5*(4), 529–530. https://doi.org/10.1901/jeab.1962.5-529

## License

MIT. See [LICENSE](LICENSE).
