"""Run one bounded agent attempt offline and record what happened.

    python3 runner/trial.py tasks/list-identity/task.json --config config.json --out runs \\
        -- python3 /path/to/agent.py

The agent starts in a temporary workspace holding only PROMPT.md and starter/.
README.md describes the record, the usage protocol and what this does not isolate.
"""
import argparse
import datetime
import hashlib
import json
import os
import pathlib
import platform
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from decimal import Decimal

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "schema"))
import validate  # noqa: E402

MAX_VIOLATIONS = 50
MAX_LINE_BYTES = 1 << 16
DRAIN_SECONDS = 2
POLL_SECONDS = 0.05
KEPT_VARIABLES = ("PATH", "LANG", "DEVELOPER_DIR")
TRIAL_ID = r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}"
DIGEST = r"sha256:[0-9a-f]{64}"


class InputError(ValueError):
    """The request is unusable, so no trial was created."""


class ExportError(Exception):
    """The task cannot be exported safely, so the agent must not start."""


class EnvironmentMismatch(Exception):
    """The installed toolchain cannot run this task, so the agent must not start."""


def is_text(value):
    return type(value) is str and bool(value.strip())


CONFIG = {
    "condition": lambda v: v in ("baseline", "intervention"),
    "agentBuild": is_text,
    "model": is_text,
    "reasoning": lambda v: v is None or is_text(v),
    "skillDigest": lambda v: v is None or (type(v) is str and bool(re.fullmatch(DIGEST, v))),
    "allowedTools": lambda v: type(v) is list and all(map(is_text, v)),
    "environmentId": is_text,
}


def check_config(config):
    if type(config) is not dict:
        raise InputError("config: must be a JSON object")
    if set(config) != set(CONFIG):
        raise InputError(f"config: needs exactly these fields: {', '.join(CONFIG)}")
    for name, usable in CONFIG.items():
        if not usable(config[name]):
            raise InputError(f"config: {name} is not usable")


def read_json(path):
    try:
        return json.loads(pathlib.Path(path).read_text("utf-8"))
    except (OSError, ValueError, RecursionError) as error:
        raise InputError(f"{path}: {error}") from error


def ask(*command):
    """Return the output of a trusted toolchain command."""
    return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, check=True, timeout=120).stdout.decode()


def find(pattern, text):
    match = re.search(pattern, text, re.MULTILINE)
    if not match:
        raise ValueError(f"unexpected toolchain output: {text[:200]!r}")
    return match[1]


def version(text):
    return tuple(map(int, text.split(".")))


def read_environment(simulator_runtime):
    """Describe the installed toolchain and the newest runtime matching the task's."""
    number = r"([0-9]+(?:\.[0-9]+)+)"
    listing = json.loads(ask("xcrun", "simctl", "list", "runtimes", "-j"))
    matching = [
        (version(item["version"]), item["version"], item["buildversion"])
        for item in listing["runtimes"]
        if ".iOS-" in item["identifier"] and item["isAvailable"]
        and version(item["version"])[:2] == version(simulator_runtime)]
    _, runtime, build = max(matching, default=(None, None, None))
    return {
        "xcodeBuild": find(r"^Build version (\S+)$", ask("xcodebuild", "-version")),
        "sdkVersion": find(f"^{number}$", ask(
            "xcrun", "--sdk", "iphonesimulator", "--show-sdk-version")),
        "runtimeVersion": runtime,
        "runtimeBuild": build,
        "swiftVersion": find(rf"\bSwift version {number}", ask("xcrun", "swift", "--version")),
        "architecture": platform.machine(),
    }


def require_environment(environment, manifest):
    if version(environment["sdkVersion"]) < version(manifest["minimumSDK"]):
        raise EnvironmentMismatch(f"minimumSDK: needs {manifest['minimumSDK']}, "
                                  f"found {environment['sdkVersion']}")
    if environment["runtimeVersion"] is None:
        raise EnvironmentMismatch(
            f"simulatorRuntime: iOS {manifest['simulatorRuntime']} is not installed")


def read_tree(root):
    """Yield (name, bytes, problem) for each file under root, never following a link."""
    pending = [root]
    while pending:
        path = pending.pop()
        name = path.relative_to(root).as_posix()
        try:
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode):
                pending.extend(sorted(path.iterdir(), reverse=True))
            elif not stat.S_ISREG(info.st_mode):
                yield name, None, "is a link or special file"
            elif info.st_mode & 0o111:
                yield name, None, "is executable"
            elif info.st_size > validate.MAX_FILE_BYTES:
                yield name, None, f"is larger than {validate.MAX_FILE_BYTES} bytes"
            else:
                yield name, path.read_bytes(), None
        except OSError as error:
            yield name, None, f"cannot be read ({type(error).__name__})"


def write_tree(root, files):
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def export(task, manifest, workspace):
    """Recheck and copy the prompt and starter, and return the workspace as {name: bytes}."""
    prompt, problem = validate.locate(task, manifest["prompt"], directory=False)
    if problem:
        raise ExportError(f"prompt: {problem}")
    files = {"PROMPT.md": prompt.read_bytes()}
    for name, data, problem in read_tree(task / manifest["starter"]):
        if problem:
            raise ExportError(f"starter: {name!r} {problem}")
        files["starter/" + name] = data
    write_tree(workspace, files)
    # Check the copy, because the task could have changed after it was validated.
    if validate.starter_digest(workspace / "starter") != manifest["starterDigest"]:
        raise ExportError("starter: changed after it was validated")
    return files


def collect(workspace, exported, editable):
    """Return (starter files with only the allowed edits, violations)."""
    allowed = {"starter/" + name for name in editable}
    result, seen, violations = dict(exported), set(), []
    for name, data, problem in read_tree(workspace):
        if name not in exported:
            problem = "is not part of the export"
        elif not problem and data != exported[name] and name not in allowed:
            problem = "is not editable"
        elif not problem:
            result[name] = data
        seen.add(name)
        if problem:
            violations.append(f"{name}: {problem}")
        if len(violations) == MAX_VIOLATIONS:
            break
    else:
        violations += [f"{name}: is missing" for name in sorted(set(exported) - seen)]
    starter = {n[len("starter/"):]: d for n, d in result.items() if n != "PROMPT.md"}
    return starter, violations[:MAX_VIOLATIONS]


def make_patch(scratch):
    """Return a Git patch, relative to the starter, from scratch/a to scratch/b."""
    # Ignore the maintainer's Git configuration, and any repository around the scratch folder,
    # so the same edit gives the same patch.
    scratch = scratch.resolve()
    env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(scratch),
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CEILING_DIRECTORIES": str(scratch.parent)}
    result = subprocess.run(
        ["git", "diff", "--no-index", "--no-prefix", "--no-ext-diff", "--no-textconv",
         "--no-color", "--binary", "a", "b"],
        cwd=scratch, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    if result.returncode not in (0, 1) or result.stderr:
        raise OSError(f"git diff failed: {result.stderr.decode(errors='replace')[:500]}")
    return result.stdout


class Usage:
    """Read cumulative `usage: {...}` lines from the agent's standard output."""

    def __init__(self):
        self.tokens = self.cost = self.error = None
        self.pending = b""

    def feed(self, chunk):
        *lines, rest = (self.pending + chunk).split(b"\n")
        for line in lines:
            self.read(line)
        # Truncating keeps a flood cheap and still makes an oversized report malformed.
        self.pending = rest[:MAX_LINE_BYTES]

    def read(self, line):
        if not line.startswith(b"usage: "):
            return
        try:
            report = json.loads(line[len(b"usage: "):])
            tokens, cost = report["tokens"], report.get("cost", self.cost)
            if type(tokens) is not int or tokens < (self.tokens or 0):
                raise ValueError("tokens must be a cumulative count")
            if cost is not None:
                self.check_cost(cost)
            elif self.cost:
                raise ValueError("cost cannot become unknown again")
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
            self.error = f"unusable usage report: {type(error).__name__}: {error}"[:300]
            return
        self.tokens, self.cost = tokens, cost

    def finish(self, ended):
        """Read a last line without a newline. It is only half written if output has not ended."""
        error = self.error
        self.read(self.pending)
        if not ended:
            self.error = error

    def check_cost(self, cost):
        if set(cost) != {"amount", "currency"}:
            raise ValueError("cost needs an amount and a currency")
        if not re.fullmatch(r"[0-9]{1,9}(\.[0-9]{1,9})?", cost["amount"]):
            raise ValueError("cost amount must be a decimal string")
        if not re.fullmatch(r"[A-Z]{3}", cost["currency"]):
            raise ValueError("cost currency must be a three-letter code")
        if self.cost and (cost["currency"] != self.cost["currency"]
                          or Decimal(cost["amount"]) < Decimal(self.cost["amount"])):
            raise ValueError("cost must be cumulative in one currency")


def kill_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass  # The group is empty. macOS reports a group of zombies as a permission error.


def drive(process, limits, usage, stop):
    """Wait for the agent or a limit, stop its process group, and return (reason, seconds)."""
    started = time.monotonic()
    os.set_blocking(process.stdout.fileno(), False)

    def pump(seconds):
        """Read one chunk. Return False at end of file."""
        if not selector.select(seconds):
            return True
        chunk = os.read(process.stdout.fileno(), 1 << 16)
        usage.feed(chunk)
        return bool(chunk)

    def limit_reached():
        if usage.tokens is not None and usage.tokens >= limits["tokens"]:
            return "token-limit"
        if elapsed >= limits["wallSeconds"]:
            return "wall-limit"
        return "agent-error" if usage.error else None

    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        open_output = True
        try:
            while True:
                exited = process.poll() is not None
                elapsed = time.monotonic() - started
                reason = "cancelled" if stop else limit_reached()
                if exited or reason:
                    break
                if open_output:
                    open_output = pump(POLL_SECONDS)
                else:
                    time.sleep(POLL_SECONDS)
        finally:
            kill_group(process)
            process.wait()
        # End of file proves that every process holding the output pipe is gone.
        drain_until = time.monotonic() + DRAIN_SECONDS
        while open_output and time.monotonic() < drain_until:
            open_output = pump(POLL_SECONDS)
    if not reason:
        usage.finish(ended=not open_output)
        reason = limit_reached()
    if not reason and process.returncode != 0:
        reason = "agent-error"
    if not reason and open_output:
        reason = "background-process"
    return reason or "completed", elapsed


def write_file(path, data):
    """Write durably, so that a visible file is always complete."""
    partial = path.with_name(path.name + ".partial")
    with partial.open("wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    partial.replace(path)


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")


def run_trial(path, config, command, out, trial_id=None, stop=()):
    """Run one attempt at the task whose manifest is at path, and return its record.

    A true `stop` cancels the attempt. It is polled, so cleanup is never interrupted.
    """
    manifest, errors = validate.inspect(path)
    if errors:
        raise InputError("\n".join(errors))
    check_config(config)
    trial_id = uuid.uuid4().hex if trial_id is None else trial_id
    if not re.fullmatch(TRIAL_ID, trial_id):
        raise InputError("trial id: use letters, digits, hyphens and underscores")
    home = pathlib.Path(out).absolute() / trial_id
    home.parent.mkdir(parents=True, exist_ok=True)
    try:
        home.mkdir(mode=0o700)  # Atomic, so one id can never run or be counted twice.
    except FileExistsError:
        raise InputError(f"trial id: {trial_id!r} was already used") from None

    def log(event, **detail):
        with (home / "events.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps({"at": now(), "event": event, **detail}) + "\n")
            file.flush()
            os.fsync(file.fileno())

    record = {
        "schemaVersion": 3,
        "trialId": trial_id,
        "startedAt": now(),
        "taskId": manifest["id"],
        "taskRevision": manifest["revision"],
        "starterDigest": manifest["starterDigest"],
        **{name: config[name] for name in CONFIG},
        "environment": None,
        "system": f"{platform.system()} {platform.release()} {platform.machine()}",
        "runnerDigest": "sha256:" + hashlib.sha256(
            pathlib.Path(__file__).read_bytes()).hexdigest(),
        "limits": dict(manifest["limits"]),
        "agentLaunched": False,  # None only while the operating system starts the agent.
        "elapsedSeconds": None,
        "tokens": None,
        "cost": None,
        "candidateDigest": None,
        "violations": [],
    }
    log("started", trialId=trial_id)
    usage = Usage()
    temp = None
    try:
        temp = pathlib.Path(tempfile.mkdtemp(prefix="trial-"))
        try:
            record["environment"] = read_environment(manifest["simulatorRuntime"])
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as error:
            raise EnvironmentMismatch(f"cannot read the toolchain: {error!r}") from error
        require_environment(record["environment"], manifest)
        workspace = temp / "workspace"
        for name in ("workspace", "home", "scratch"):
            (temp / name).mkdir()
        exported = export(pathlib.Path(path).absolute().parent, manifest, workspace)
        log("exported", files=sorted(exported))
        if stop:
            reason = "cancelled"
        else:
            env = {name: os.environ[name] for name in KEPT_VARIABLES if name in os.environ}
            env.update(HOME=str(temp / "home"), TMPDIR=str(temp / "scratch"))
            record["agentLaunched"] = None
            try:
                process = subprocess.Popen(
                    command, cwd=workspace, env=env, start_new_session=True,
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            except (OSError, ValueError):  # Popen raises these only if the command never ran.
                record["agentLaunched"] = False
                raise
            record["agentLaunched"] = True
            with process:
                reason, elapsed = drive(process, manifest["limits"], usage, stop)
            record["elapsedSeconds"] = round(elapsed, 3)
            log("stopped", reason=reason, exitCode=process.returncode, usageError=usage.error)
            starter, record["violations"] = collect(workspace, exported, manifest["editable"])
            before = {name: exported["starter/" + name] for name in starter}
            write_tree(temp / "diff/a", before)
            write_tree(temp / "diff/b", starter)
            record["candidateDigest"] = validate.starter_digest(temp / "diff/b")
            write_file(home / "candidate.patch", make_patch(temp / "diff"))
    except (ExportError, EnvironmentMismatch, ValueError, OSError,
            subprocess.SubprocessError) as error:
        reason = "infrastructure-error"
        log("error", detail=f"{type(error).__name__}: {error}")
    finally:
        if temp:
            remove(temp, log)
    if stop:
        reason = "cancelled"
    if reason in ("cancelled", "infrastructure-error"):
        status = "invalid"
    elif reason != "completed" or record["violations"]:
        status = "failed"
    else:
        status = "collected"
    record.update(tokens=usage.tokens, cost=usage.cost, stopReason=reason, status=status)
    write_file(home / "trial.json", (json.dumps(record, indent=2) + "\n").encode())
    log("finished", status=status, reason=reason)
    return record


def remove(temp, log):
    """Delete the workspace, even if the agent locked some of its directories."""
    for folder, names, _ in os.walk(temp):
        for name in names:
            path = os.path.join(folder, name)
            if not os.path.islink(path):
                try:
                    os.chmod(path, 0o700)
                except OSError:
                    pass
    try:
        shutil.rmtree(temp)
    except (OSError, RecursionError) as error:
        log("cleanup-failed", detail=f"{type(error).__name__}: {error}")
        print(f"could not remove {temp}: {error}", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="Run one bounded agent attempt offline.")
    parser.add_argument("manifest", metavar="task.json")
    parser.add_argument("--config", required=True, help="JSON file naming the exact configuration")
    parser.add_argument("--out", required=True, help="private directory for trial records")
    parser.add_argument("--trial-id", help="refused if it was used before (default: random)")
    parser.add_argument("agent", nargs="+", help="agent command, after --")
    args = parser.parse_args()
    stop = []
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda received, frame: stop.append(received))
    try:
        record = run_trial(args.manifest, read_json(args.config), args.agent, args.out,
                           trial_id=args.trial_id, stop=stop)
    except InputError as error:
        print(error, file=sys.stderr)
        sys.exit(2)
    print(f"{record['trialId']}: {record['status']} ({record['stopReason']})")
    sys.exit({"collected": 0, "failed": 1, "invalid": 3}[record["status"]])


if __name__ == "__main__":
    main()
