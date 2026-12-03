"""Beam sandbox snapshots taken in the same second overwrite each other.

    python demo.py

Starts 3 sandboxes from one Sandbox(...) object, writes a different
/whoami.txt into each, snapshots all 3 at once with
create_image_from_filesystem(), then starts a new sandbox from each image ID
it got back and reads /whoami.txt.

Needs `pip install beam-client`, and either `beam login` or BEAM_TOKEN (in the
environment, or in .env: see .env.example). What the Beam SDK prints goes to
logs/<time>.log, so the terminal shows only the steps. It takes about 10
seconds and starts at most six 1-CPU sandboxes, all terminated at the end.
"""

import contextlib
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent

# BEAM_TOKEN can come from .env. A value already in the environment wins.
if (HERE / ".env").exists():
    for line in (HERE / ".env").read_text().splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export ") :]
        name, sep, value = line.partition("=")
        if sep and name and not name.startswith("#"):
            os.environ.setdefault(name.strip(), value.strip().strip("'\""))
if not os.environ.get("BEAM_TOKEN") and not Path("~/.beam/config.ini").expanduser().exists():
    sys.exit("No Beam login: put BEAM_TOKEN in .env (see .env.example), or run `beam login`.")

from beam import Image, Sandbox  # noqa: E402  (imported after .env is read)

# Three, not two: the calls take a few milliseconds to send, so they can
# straddle the start of a new second, but then at most one of the three is
# alone in it.
COUNT = 3

log_path = HERE / "logs" / f"{time.strftime('%Y%m%d-%H%M%S')}.log"
log_path.parent.mkdir(exist_ok=True)
log = open(log_path, "w", buffering=1)
terminal = sys.stdout


def say(text: str = "") -> None:
    """Prints to the terminal, and to the log with the time."""
    print(text, file=terminal, flush=True)
    print(f"{time.strftime('%H:%M:%S')}  {text}", file=log, flush=True)


def run(sandbox, command: str) -> str:
    """Runs a shell command in a sandbox and returns what it printed."""
    process = sandbox.process.exec("sh", "-c", command)
    process.wait()
    return process.stdout.read().strip()


started = []
say(f"What the Beam SDK prints goes to {log_path.relative_to(HERE)}.")
try:
    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        say()
        say(f"1. Start {COUNT} sandboxes from one Sandbox(...) object.")
        say("   (The first run in a workspace builds the image, about a minute.)")
        template = Sandbox(name="snapshot-race-demo", cpu=1, memory=1024)
        for i in range(COUNT):
            sandbox = template.create()
            started.append(sandbox)
            say(f"   sandbox {i}: {sandbox.container_id}")

        say()
        say("2. Write a different /whoami.txt into each one.")
        for i, sandbox in enumerate(started):
            say(f"   sandbox {i}: {run(sandbox, f'echo I am sandbox {i} > /whoami.txt; cat /whoami.txt')}")

        say()
        say(f"3. Snapshot all {COUNT} at the same time with create_image_from_filesystem().")
        with ThreadPoolExecutor(COUNT) as threads:
            image_ids = list(threads.map(lambda s: s.create_image_from_filesystem(), started))
        for i, image_id in enumerate(image_ids):
            say(f"   sandbox {i} -> image {image_id}")
        distinct = sorted(set(image_ids))
        if len(distinct) == 1:
            say(f"   All {COUNT} calls succeeded, and they all returned the same image ID.")
        else:
            say(f"   All {COUNT} calls succeeded. They returned {len(distinct)} different image IDs.")

        say()
        say("4. Start a new sandbox from each image and read its /whoami.txt.")
        found = {}
        for image_id in distinct:
            sandbox = Sandbox(
                name="snapshot-race-demo-restore", cpu=1, memory=1024, image=Image.from_id(image_id)
            ).create()
            started.append(sandbox)
            found[image_id] = run(sandbox, "cat /whoami.txt")
        wrong = 0
        for i, image_id in enumerate(image_ids):
            ok = found[image_id] == f"I am sandbox {i}"
            wrong += not ok
            say(f"   sandbox {i}'s snapshot: {found[image_id]}{'' if ok else '   <- WRONG'}")

        say()
        if wrong:
            say(f"Result: {wrong} of {COUNT} snapshots are gone. Their calls reported success, and the")
            say("image ID they returned holds another sandbox's files.")
        else:
            say("Result: no collision. Each snapshot got its own image ID and kept its own files.")
except BaseException:
    log.flush()
    print("\nStopped. The last lines the Beam SDK printed:", file=terminal)
    print("\n".join(log_path.read_text().splitlines()[-15:]), file=terminal)
    raise
finally:
    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        say()
        say(f"Terminating the {len(started)} sandboxes this run started.")
        for sandbox in started:
            try:
                sandbox.terminate()
            except Exception as exc:
                say(f"   Couldn't terminate {sandbox.container_id}: {exc}")
