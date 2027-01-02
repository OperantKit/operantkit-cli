# When the command fails

:jp: [日本語版](../ja/diagnostics.md)

An error that `operantkit-py` does not handle ends the command with status `1`. stderr gets two lines, and the details, including the Python traceback, go to one JSON file, the diagnostic bundle:

```text
operantkit-py: internal error: RuntimeError: drive: did not finish within 3 steps
operantkit-py: diagnostic bundle: ~/.operantkit/crash/20261125T134706Z-32644.json
```

The events written before the failure stay in the log at `--output`. No bundle is written for status `2`, for Ctrl-C, for an error while Python imports the packages, or when Python code calls `operantkit_cli.cli.main([...])`.

With `run-boxes`, each box that fails this way writes a bundle of its own. The two lines on stderr then name the box, and the bundle holds the `operantkit-py run` command of that box.

## Where it is written

`~/.operantkit/crash/<UTC time>-<process ID>.json`, or the directory in the environment variable `OPERANTKIT_CRASH_DIR`. If that directory cannot be written, the bundle goes to `operantkit-crash/` in the temporary directory; if that fails too, the traceback is printed on stderr instead. Bundles are never sent anywhere and never deleted by the command.

## What it contains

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
| `partial_outputs` | `path` and `size_bytes` of the log that this session began; empty if it began none. A log that already had contents is not listed |

The contents of the log are not included, and neither are environment variables.

## Personal information

The home directory is written as `~`, and the file can be read only by your account (on Windows, the permissions of the directory apply). Everything else is kept as it is. Read the file before you share it, and look for names or codes of people and animals in `--name` and `--subject`, in annotations in the schedule, in the exception message, and in paths outside the home directory (for example a lab's shared drive).

## Reporting a problem

Issues are public.

1. Open the file named on stderr, and replace what should not be public (for example with `REDACTED`).
2. Open a [new issue](https://github.com/OperantKit/operantkit-cli/issues/new), and write what you ran and what you expected.
3. Paste the contents of the file into a code block that starts with ```` ```json ````.
4. If the failure also happens with `--backend virtual`, say so and give that command; it can be rerun without your device. Do not attach a subject's log.
