# Running with a device on a serial port

:jp: [日本語版](../ja/serial.md)

`--backend serial --port DEVICE` takes responses from a device (for example a microcontroller wired to a lever and a feeder) instead of the virtual subject, on the computer's monotonic clock. It needs pyserial (`pip install pyserial`). The device speaks the [experiment-io](https://github.com/OperantKit/experiment-io) serial format, one JSON object per line:

```text
device -> computer   {"op": 0, "ts": 12.345, "kind": "response"}
computer -> device   {"cmd": "reinforcer", "op": 0, "duration": 0.5}
```

```bash
operantkit-py run --backend serial --port /dev/cu.usbmodem1 --schedule "CRF" \
    --output crf.okl --exit-reinforcers 20
```

<a id="concurrent-on-a-serial-port"></a>
With a concurrent schedule, `op` says which operandum: 0 for the first component of `Conc(...)`, 1 for the second, and so on. The device puts the number in each response, and gets it back in the command for the reinforcer of that component. All operanda are on `--port`, and all commands go to that port or to `--reinforcer-port`. A response whose `op` belongs to no component is not recorded; stderr says so once for each such `op`.

```bash
operantkit-py run --backend serial --port /dev/cu.usbmodem1 --schedule "Conc(VI 30-s, VI 60-s, COD=2-s)" \
    --output conc.okl --exit-time 1800
```

Lines that arrived before the session starts are discarded. Session times are the computer's receipt times; the device's `ts` is written in the `device_time` column of `response`, as a record only. The header has `clock_type = "monotonic"` (`"perf_counter"` where `time.monotonic` is coarser than 1 ms, as on Windows with Python 3.11), `backend = "serial"`, and `session_start` (the clock reading at the start; event times are on the same clock, so subtract it for times from the session start). Commands that a particular device needs before or after a session (for example to start or stop it) are not sent.

This is `--decision host` (the default): this process decides the contingency, and the header says `decision = "host"`. With `--decision device`, the device on `--port` decides it: the command sends `load` and `start`, records the device's events, and stops after `--exit-reinforcers` reinforcers (required). The header then has `decision = "device"`, `clock_type = "device"`, `device_firmware`, and `session_start` = the device's `ts` at `started`; every line carries the device's `ts` (after a restart of the device, see [below](#on-a-device-that-decides)). A schedule the device cannot decide (a compound schedule, or a random one without `@algorithm("fleshler-hoffman", seed=N)`) is refused with exit status 2 before the log is created and before `start` is sent; the message says to run it with `--decision host`. `--decision` with `--backend virtual` is also exit status 2.

```bash
operantkit-py run --backend serial --port /dev/cu.usbmodem1 --schedule "CRF" \
    --output crf.okl --exit-reinforcers 20 --decision device
```

## One reader per port

Two programs that read responses from the same port each get only part of them. `operantkit-py run` therefore refuses, with exit status 2, a `--port` that another `operantkit-py run` is reading. If you need it anyway, `--share-port` runs the session, and the header says `shared_port = true`; the log of the session that was there first does not. Sending reinforcer commands to a port that another session reads is not affected. A program that does not lock the port, such as a serial monitor, is not noticed. On Windows a serial port opens for one program at a time, whatever the options.

## Two subjects, one feeder

`--reinforcer-port DEVICE` sends the reinforcer commands to another device than the one the responses come from. Several sessions can name the same feeder, so two subjects can respond on two devices, each on its own schedule, and be fed by one:

```bash
operantkit-py run --backend serial --port /dev/cu.lever1 --reinforcer-port /dev/cu.feeder \
    --schedule "VI 30-s" --output subject1.okl --exit-time 1800 &
operantkit-py run --backend serial --port /dev/cu.lever2 --reinforcer-port /dev/cu.feeder \
    --schedule "FR 10" --output subject2.okl --exit-time 1800 &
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
## When the port to the device fails

The session goes on. Its clock, the time-based schedules and the exit condition are not affected, and the command tries to open the same port again every 0.5 s, without a limit. When it succeeds, responses are recorded and reinforcers are sent as before. The log says what happened, one line each time, written at once:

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

## When the disk is slow or full

With `--backend serial`, another thread writes the log, so a busy disk delays neither the responses nor the reinforcers. If the log cannot be written, stderr says so at once, the session goes on, and the lines are kept in memory and written as soon as that is possible. At the end the command tries for 5 more seconds; if lines are still missing, it says how many and exits with status `1`. If the process is killed or the computer goes down, the lines that were not written yet are lost: normally the last few milliseconds, more while the disk is busy or full.

## Limitations

- **Serial: one port for all operanda.** With a concurrent schedule, the responses of every operandum come from `--port`; operanda on separate ports cannot be combined into one session. `--decision device` does not take concurrent schedules. This was tried on simulated devices, not with a real board that has two operanda. The hardware-in-the-loop backend of experiment-io cannot be selected from this command.
