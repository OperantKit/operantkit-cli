# Several boxes at once (`run-boxes`)

:jp: [日本語版](../ja/run-boxes.md)

`operantkit-py run-boxes TABLE` runs one session per operant box, all at once, from a table that says which subject is in which box. The table is a [TOML](https://toml.io) file. For example, `boxes.toml`:

```toml
[defaults]                        # for every box that does not say otherwise
schedule = "VI 30-s"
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
schedule = "FR 10"                 # this box only
```

```bash
operantkit-py run-boxes boxes.toml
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
| `session_name` | `--name` of `operantkit-py run` |
| `baud`, `reinforcer_port`, `reinforcer_baud`, `decision`, `exit_reinforcers`, `exit_time`, `reinforcer_duration`, `max_duration`, `max_steps`, `poll_interval`, `virtual_rate_hz`, `seed` | The option of `operantkit-py run` with the same name |

`[defaults]` takes every key except `name`, `subject`, and `output`. Paths are relative to the directory of the table.

- **All or none at the start.** Every box is checked, and its ports are opened, before any session starts. If one box is wrong, no box starts and no log is written; stderr names every wrong box. (A device with `decision = "device"` can still refuse its schedule after the start; that box then ends with `error`.) An `output` that exists already is refused, so give new paths for each day.
- **Independent afterwards.** Each box is an `operantkit-py run` process of its own. A box that fails does not stop the others, and the boxes go on to their end if `run-boxes` itself is killed or its terminal is closed. The sessions start one after the other without waiting, but not at the same instant; each log has its own `session_start`.
- **States.** One tab-separated line per change: time, box, subject, state, details. The states are `running`, `disconnected`, `reconnected`, `log-failing`, `log-recovered`, `finished`, `error`, and `interrupted`. `log-failing` means that the log cannot be written for now (see [When the disk is slow or full](serial.md#when-the-disk-is-slow-or-full)); on Windows it is not shown. What a failed box said goes to stderr with its name.
- **A port that fails.** The box goes on to its exit condition and tries to open the port again, as `operantkit-py run` does (see [When the port to the device fails](serial.md#when-the-port-fails)). `run-boxes` prints `disconnected` when the port is gone and `reconnected` when it is open again, with the port and how long it was gone:

  ```text
  09:41:10	box1	R01	disconnected	/dev/cu.usbmodem1: trying to open it again
  09:41:13	box1	R01	reconnected	/dev/cu.usbmodem1: gone for 2.5 s
  ```

  These lines are read from the log of the box, so nothing is lost if nobody watches the screen. A box with `exit_reinforcers` needs `max_duration` too, or it does not end while its device stays away.
- **Stopping.** Ctrl-C ends every box, and their logs stop where they were. To end one box only, use `kill -INT` with its `pid`.
- **One feeder for several boxes.** Give them the same `reinforcer_port`, at one baud rate (see [Two subjects, one feeder](serial.md#two-subjects-one-feeder)).
- **Exit status.** `0`: every box finished, also when a port was gone for some of the time. `1`: a box ended with an error. `2`: no box was started. `130`: Ctrl-C.

A box that is not in the table can still be run by hand with `operantkit-py run` at the same time.

## Limitations

- **Delay with several boxes.** With the default `--decision host`, all boxes share the computer, so the delay from a response to the reinforcer command can grow with their number. Measured with `run-boxes` on pseudo-terminals (`CRF`, 10-minute sessions, three runs each, 8-core Apple M1, macOS, Python 3.11, other programs running with a load average of 1.6 to 4.4):

  | Boxes | Responses | Median | 99th percentile (each run) | Longest |
  |---|---|---|---|---|
  | 1 | 5,018 | 2.8 ms | 4.20 ms (4.19, 4.14, 4.24) | 15.7 ms |
  | 8 | 40,278 | 1.9 ms | 4.18 ms (4.17, 2.48, 4.33) | 33.7 ms |

  The 99th percentile with 8 boxes was 0.02 ms lower than with one, which is less than the runs differ among themselves: no effect of 8 boxes was seen. The tail was longer in earlier runs, one per number of boxes, at a load average of 4 to 7: the 99th percentile was 15 ms with one box and 10 ms with 8; with 16 boxes it was 18 ms, and 0.21 % of the delays were longer than 100 ms. These times do not include USB, the device's firmware, or the feeder, and no real device, other schedule, or longer session was measured. Measure on your own computer before you rely on a delay.
- **Several boxes and real USB devices.** That one box can lose its port and get it back while seven others run was tried on pseudo-terminals, not by pulling the cable of a real device.
