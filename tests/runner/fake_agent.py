"""A scripted agent for runner tests. It starts in the exported workspace."""
import json
import os
import pathlib
import subprocess
import sys
import time

SOURCE = pathlib.Path("starter/Sources/Counter.swift")
SLEEPER = "import time; time.sleep(60)"


def fix():
    SOURCE.write_text(SOURCE.read_text().replace("value - 1", "value + 1"))


def report(tokens, **cost):
    print("usage: " + json.dumps({"tokens": tokens, **cost}), flush=True)


def spawn(note, **options):
    child = subprocess.Popen([sys.executable, "-c", SLEEPER], **options)
    pathlib.Path(note).write_text(f"{os.getpid()} {child.pid}")


def main(mode, *args):
    if mode == "fix":
        print("ordinary output is not a usage report")
        fix()
        report(400)
        report(1200, cost={"amount": "0.0125", "currency": "USD"})
    elif mode == "look":
        files = sorted(p.as_posix() for p in pathlib.Path(".").rglob("*") if p.is_file())
        pathlib.Path(args[0]).write_text(json.dumps({"files": files, "env": dict(os.environ)}))
    elif mode == "hang":
        fix()
        spawn(args[0])
        time.sleep(60)
    elif mode == "leave-child":
        fix()
        spawn(args[0])
    elif mode == "escape":
        spawn(args[0], start_new_session=True)
    elif mode == "spend":
        for tokens in args:
            report(int(tokens))
        time.sleep(60)
    elif mode == "say":
        sys.stdout.write(args[0])
    elif mode == "flood":
        while True:
            sys.stdout.write("x" * 65536)
    elif mode == "crash":
        fix()
        sys.exit(3)
    elif mode == "python":
        exec(args[0])
    elif mode != "idle":
        sys.exit(f"unknown mode {mode}")


if __name__ == "__main__":
    main(*sys.argv[1:])
