# Beam Sandbox Snapshot ID Collision

When two Beam sandboxes made from the same `Sandbox(...)` object are
snapshotted in the same second, both snapshots get the same image ID. Both
calls report success, but the image holds only one sandbox's files; the other
snapshot is gone. This repo shows it in about 30 seconds with three small
sandboxes. Snapshotted a second apart, the same three keep their files.

## Run it

```bash
pip install beam-client   # the Beam SDK
cp .env.example .env      # then put your API key in .env, or run `beam login`
python demo.py
```

It starts at most nine 1-CPU sandboxes, no more than four at a time, for a
few seconds each, and terminates them all by the end. The first run in a workspace also builds the sandbox image,
which takes about a minute.

## What it does

1. Starts 3 sandboxes from one `Sandbox(...)` object, 1 s apart: define the
   setup once, call `.create()` several times. Only the first `.create()` does
   the setup work (checking the image, syncing files, registering the stub,
   about 1.4 s here); the rest take about 0.1 s each. The second between them
   shows that when they start doesn't matter.
2. Writes a different `/whoami.txt` into each: `I am sandbox 0`, `1` and `2`.
3. Calls `create_image_from_filesystem()` on the three one second apart, each
   from its own thread and half a second into its second, so network delay
   can't move two calls into the same second.
4. Starts a new sandbox from each image ID it got back, reads its
   `/whoami.txt` and terminates it.
5. Calls `create_image_from_filesystem()` on all three again, now at the same
   time, from three threads, as a thread pool or `asyncio.gather` would.
6. Reads the images back as in step 4.

## Example (3 Dec 2026)

```
1. Start 3 sandboxes from one Sandbox(...) object, 1 s apart.
   sandbox 0: sandbox-b7c41a9d-62db-4c82-a3ed-8b5fcb76a627-2e2eb736  (started 14:00:07)
   sandbox 1: sandbox-b7c41a9d-62db-4c82-a3ed-8b5fcb76a627-03148a5b  (started 14:00:08)
   sandbox 2: sandbox-b7c41a9d-62db-4c82-a3ed-8b5fcb76a627-8d7bfb95  (started 14:00:09)

2. Write a different /whoami.txt into each one.
   sandbox 0: I am sandbox 0
   sandbox 1: I am sandbox 1
   sandbox 2: I am sandbox 2

3. Snapshot the 3 one second apart with create_image_from_filesystem().
   sandbox 0 -> image b7c41a9d-62db-4c82-a3ed-8b5fcb76a627-1796335211  (14:00:11)
   sandbox 1 -> image b7c41a9d-62db-4c82-a3ed-8b5fcb76a627-1796335212  (14:00:12)
   sandbox 2 -> image b7c41a9d-62db-4c82-a3ed-8b5fcb76a627-1796335213  (14:00:13)
   All 3 calls succeeded, and they returned 3 different image IDs.

4. Start a new sandbox from each image and read its /whoami.txt.
   sandbox 0's snapshot: I am sandbox 0
   sandbox 1's snapshot: I am sandbox 1
   sandbox 2's snapshot: I am sandbox 2

5. Snapshot all 3 again, this time at the same moment.
   sandbox 0 -> image b7c41a9d-62db-4c82-a3ed-8b5fcb76a627-1796335228  (14:00:28)
   sandbox 1 -> image b7c41a9d-62db-4c82-a3ed-8b5fcb76a627-1796335228  (14:00:28)
   sandbox 2 -> image b7c41a9d-62db-4c82-a3ed-8b5fcb76a627-1796335228  (14:00:28)
   All 3 calls succeeded, and they all returned the same image ID.

6. Start a new sandbox from each image and read its /whoami.txt.
   sandbox 0's snapshot: I am sandbox 2   <- WRONG
   sandbox 1's snapshot: I am sandbox 2   <- WRONG
   sandbox 2's snapshot: I am sandbox 2

Result: one second apart, 3 of 3 snapshots kept their own files.
At the same moment, 2 of 3 are gone. Their calls reported success,
and the image ID they returned holds another sandbox's files.
```

A sandbox's ID is `sandbox-<stub>-<random>`, and all three share the stub
`b7c41a9d-…` (see below). An image ID is that stub plus the Unix second the
snapshot request arrived in, shown in brackets in local time: `1796335228` is
14:00:28 Pacific. Requested a second apart, the snapshots get three IDs;
requested at once, they share one. When the sandboxes started doesn't matter:
these started a second apart and still collided. Which sandbox's files end up
in the image varies from run to run; in five runs on 3 Dec it was sandbox 0,
2, 2, 0 and 2.

## Why it happens

Beam keeps a record of a sandbox's setup, called a stub. The SDK creates one
stub per `Sandbox(...)` object and reuses it for every `create()` on that
object. A snapshot's image ID is that stub's ID plus the current time in whole
seconds, so snapshots of sandboxes from one object, requested in the same
second, get the same ID. Nothing checks whether the ID is already taken: each
snapshot is uploaded under it, and the last upload replaces the others.

Code pointers, in beta9 at commit 3c06dedf:

- `pkg/types/image.go:11-13`: `SnapshotImageID` is
  `fmt.Sprintf("%s-%d", stubID, at.Unix())`, the stub ID plus whole seconds.
- `pkg/abstractions/pod/sandbox.go:1142`: the gateway picks the ID,
  `SnapshotImageID(container.StubId, time.Now())`, when the request arrives,
  and doesn't check whether it exists.
- `sdk/src/beta9/abstractions/base/runner.py:580`: once a `Sandbox` object
  has its stub, `prepare_runtime` returns early, so every `create()` on the
  object reuses it. A new `Sandbox(...)` object gets a new stub:
  `sdk/src/beta9/abstractions/sandbox.py:428` asks for one with
  `force_create_stub=True`, which skips stub reuse in
  `pkg/repository/vm_batch.go:79`.
- `pkg/worker/image_snapshot.go:122`, `:161`, `:182`: the worker pushes the
  image to the registry as `<repository>:<image id>`, then uploads the image's
  index under the same ID. Both replace whatever is already there.

## Who hits it

Anyone who makes several sandboxes from one `Sandbox(...)` object and
snapshots more than one in the same second. For example:

- running agents or RL environments in parallel and snapshotting them at the
  same step;
- a backend that defines one `Sandbox(...)` and gives each user a sandbox
  from it. Two users who save in the same second can get each other's files
  back. That follows from the demo; it hasn't been tried with real users.

Not affected:

- sandboxes from separate `Sandbox(...)` objects, as in the SDK's examples,
  which call `.create()` once per object: each object gets its own stub;
- sandboxes forked from a memory snapshot with `create_from_memory_snapshot()`:
  each fork gets a fresh copy of the stub (`pkg/abstractions/pod/pod.go:689`,
  `:892`);
- `snapshot_memory()`, whose IDs are random UUIDs
  (`pkg/worker/container_server.go:432`).

So it takes one specific pattern, reusing a `Sandbox(...)` object, plus two
filesystem snapshots requested within the same second; when the sandboxes
started doesn't matter. Snapshotting the same sandbox twice within a second
collides the same way. The gateway logs every snapshot
with its `container_id` and `image_id` (`pkg/abstractions/pod/sandbox.go:1150`),
so an `image_id` logged for two different containers is a collision that
really happened.

## How to fix

1. **Make the ID unique.** Use nanoseconds instead of seconds in
   `pkg/types/image.go:12`:

   ```go
   return fmt.Sprintf("%s-%d", stubID, at.UnixNano())
   ```

   The only code that reads an ID back is `SnapshotImageStub`
   (`pkg/types/image.go:17`, used for access checks), and it only needs "stub
   ID, a dash, a positive whole number", so new IDs and existing ones both keep
   working. Nothing else limits the ID's length or format; the `image_id`
   column is `TEXT`. Update the expected value in `pkg/types/image_test.go:13`
   to `stubID+"-1700000000000000000"`. The ID is made on the server, so no SDK
   release is needed.

   Checked on 3 Dec without changing the checkout, through a Go overlay
   (`go test -overlay`): with both changes, the four tests that build snapshot
   IDs pass (`TestSnapshotImageStub`, `TestAuthorizeImage`,
   `TestVerifyImageBuildRejectsAnotherWorkspacesSnapshot`,
   `TestCreatePodRejectsOtherWorkspaceSnapshotImage`). Once the fix is
   deployed, step 5 of `python demo.py` should print three different image
   IDs too, and the result should end with `no collision`.
2. (Optional) **Guarantee it.** Nanoseconds make a repeat practically
   impossible. For a hard guarantee, claim the ID atomically where it's made
   (`pkg/abstractions/pod/sandbox.go:1142`), for example with a Redis `SETNX`,
   and pick a new one if it's taken. A worker checking whether the image
   exists before pushing wouldn't be enough: two workers can both check
   before either pushes.

## Logs

Each run writes `logs/<time>.log`: the steps with their times, plus
everything the Beam SDK printed, such as image builds and container IDs. If
the script stops early, it prints the last lines of that log.
