"""Beam sandbox snapshots taken in the same second overwrite each other.

    python demo.py

Starts 3 sandboxes from one Sandbox(...) object, 1 s apart, and writes a
different /whoami.txt into each. Then snapshots all 3 twice with
create_image_from_filesystem(), first one second apart, then at the same
moment, and after each round starts a new sandbox from each image ID it got
back and reads /whoami.txt. One second apart, every snapshot keeps its own
files. At the same moment, all 3 calls return one image ID, which holds only
one sandbox's files.

Needs `pip install beam-client`, and either `beam login` or BEAM_TOKEN (in the
environment, or in .env: see .env.example). What the Beam SDK prints goes to
logs/<time>.log, so the terminal shows only the steps. It takes about 30
seconds and starts at most nine 1-CPU sandboxes, no more than four at a time,
all terminated by the end.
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


def second_in(image_id: str) -> str:
    """The time an image ID ends in: Beam adds the Unix second the snapshot
    request arrived in. Empty if the ID doesn't end in one."""
    stamp = image_id.rpartition("-")[2]
    if not (stamp.isdigit() and len(stamp) == 10):
        return ""
    return time.strftime("%H:%M:%S", time.localtime(int(stamp)))


def snapshot(seconds_apart: int) -> list:
    """Calls create_image_from_filesystem() on each sandbox from its own thread
    and returns the image IDs. With seconds_apart=0 the calls go out together.
    With 1 they go out one per second, each half a second into its second, so
    network delay can't move two requests into the same second."""
    first = int(time.time()) + 1.5 if seconds_apart else time.time()

    def one(i: int) -> str:
        time.sleep(max(0.0, first + i * seconds_apart - time.time()))
        return sandboxes[i].create_image_from_filesystem()

    with ThreadPoolExecutor(COUNT) as threads:
        image_ids = list(threads.map(one, range(COUNT)))
    for i, image_id in enumerate(image_ids):
        at = second_in(image_id)
        say(f"   sandbox {i} -> image {image_id}" + (f"  ({at})" if at else ""))
    distinct = len(set(image_ids))
    if distinct == 1:
        say(f"   All {COUNT} calls succeeded, and they all returned the same image ID.")
    else:
        say(f"   All {COUNT} calls succeeded, and they returned {distinct} different image IDs.")
    return image_ids


def restore(image_ids: list) -> int:
    """Starts a new sandbox from each image, reads its /whoami.txt and
    terminates it, then shows whose files each snapshot holds. Returns how
    many hold another sandbox's files."""
    found = {}
    for image_id in sorted(set(image_ids)):
        sandbox = Sandbox(
            name="snapshot-race-demo-restore", cpu=1, memory=1024, image=Image.from_id(image_id)
        ).create()
        started.append(sandbox)
        found[image_id] = run(sandbox, "cat /whoami.txt")
        sandbox.terminate()
        started.pop()
    wrong = 0
    for i, image_id in enumerate(image_ids):
        ok = found[image_id] == f"I am sandbox {i}"
        wrong += not ok
        say(f"   sandbox {i}'s snapshot: {found[image_id]}{'' if ok else '   <- WRONG'}")
    return wrong


sandboxes = []  # the ones the snapshots are taken from
started = []  # every sandbox still running, terminated at the end
say(f"What the Beam SDK prints goes to {log_path.relative_to(HERE)}.")
try:
    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        say()
        say(f"1. Start {COUNT} sandboxes from one Sandbox(...) object, 1 s apart.")
        say("   (The first run in a workspace builds the image, about a minute.)")
        template = Sandbox(name="snapshot-race-demo", cpu=1, memory=1024)
        for i in range(COUNT):
            if i:
                time.sleep(1)
            sandbox = template.create()
            sandboxes.append(sandbox)
            started.append(sandbox)
            say(f"   sandbox {i}: {sandbox.container_id}  (started {time.strftime('%H:%M:%S')})")

        say()
        say("2. Write a different /whoami.txt into each one.")
        for i, sandbox in enumerate(sandboxes):
            say(f"   sandbox {i}: {run(sandbox, f'echo I am sandbox {i} > /whoami.txt; cat /whoami.txt')}")

        say()
        say(f"3. Snapshot the {COUNT} one second apart with create_image_from_filesystem().")
        image_ids = snapshot(seconds_apart=1)

        say()
        say("4. Start a new sandbox from each image and read its /whoami.txt.")
        apart_wrong = restore(image_ids)

        say()
        say(f"5. Snapshot all {COUNT} again, this time at the same moment.")
        image_ids = snapshot(seconds_apart=0)

        say()
        say("6. Start a new sandbox from each image and read its /whoami.txt.")
        together_wrong = restore(image_ids)

        say()
        say(f"Result: one second apart, {COUNT - apart_wrong} of {COUNT} snapshots kept their own files.")
        if together_wrong:
            say(f"At the same moment, {together_wrong} of {COUNT} are gone. Their calls reported success,")
            say("and the image ID they returned holds another sandbox's files.")
        else:
            say("At the same moment, each kept its own files too: no collision.")
except BaseException:
    log.flush()
    print("\nStopped. The last lines the Beam SDK printed:", file=terminal)
    print("\n".join(log_path.read_text().splitlines()[-15:]), file=terminal)
    raise
finally:
    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        say()
        say(f"Terminating the {len(started)} sandboxes still running.")
        for sandbox in started:
            try:
                sandbox.terminate()
            except Exception as exc:
                say(f"   Couldn't terminate {sandbox.container_id}: {exc}")
