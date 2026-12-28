# Bouwersbende code

Guide for people and AI agents who change the Bouwersbende LEGO sorter.

This repo is Basically's sorter software plus our own additions. **Their code is
the engine, ours sits next to it.** Everything here serves one goal: we can keep
pulling Basically's updates without losing our own changes.

This repo is public. Never commit passwords, keys, customer data, recordings or a
machine's own `machine.toml`.

## Rules

1. **New code goes in this folder**, in the folder of its feature.
2. **Leave Basically's code alone.** That is everything outside this folder,
   except the subfolders called `bouwersbende`. No tidying up, renaming,
   reformatting or deleting there: each of those is a conflict in a later update.
3. **The engine only imports `connect.py`.** Our code may import the engine.
4. **All machines run the same code.** What differs goes in that machine's
   `machine.toml`. No branch, repo or `if machine == ...` per machine.
5. **A setting that is left out means Basically's behaviour.**
6. **`sets` and `investigation` never stop the sorting. `discard` and `hardware`
   stop the machine safely** when they cannot do their job. A piece in the wrong
   customer's bag is worse than a machine that waits.
7. **Every feature has tests**, also for each engine method it overrides. When
   Basically renames a method, Git stays silent and only a test tells us.

Is there no way around changing a Basically file? See "Connecting to the engine".

## Where does my change go?

| I want to | Do this |
|---|---|
| Change how one of our features works | Change it in its folder here |
| Set something for one machine | Its `machine.toml` |
| Add a feature | A new folder here, connected through `connect.py` |
| Add a page | `software/sorter/frontend/src/routes/bouwersbende/` |
| Change how the engine works | Look for a setting first, then connect as below |
| Fix a bug in Basically's code | The smallest fix possible, and offer it to Basically |
| Switch off something of Basically's | A setting. Do not delete their code |

## Map

```text
software/
  bouwersbende/           our code
    connect.py            every place where the engine calls our code
    sets/                 counting by hand, saved runs, pieces to move
    investigation/        video and a trace per piece
    hardware/             what differs in our machines
      firmware/           pins and build of our Pico 2 board
    discard/              rejected pieces go to a real bin
    tests/
  sorter/backend/         Basically's engine: cameras, motors, sorting, API
    bouwersbende/         only lets Python find our folder; no code here
  sorter/frontend/src/
    routes/bouwersbende/  our pages
    lib/bouwersbende/     parts of our pages, and nav.ts for the menu
  firmware/               Basically's firmware for the control boards
```

## Features

| Feature | Folder | On or off |
|---|---|---|
| Count by hand; save, load and reset runs | `sets` | Always on |
| Pieces to move into the bags, empty bins for a retry, BrickLink list | `sets` | Always on |
| Investigation page | `investigation` | Always on |
| Pico 2 board | `hardware` | By the firmware on the board |
| Chute with its own step/dir driver | `hardware` | `machine.toml` |
| Fixed closed flap, without servos | `hardware` | `machine.toml` |
| `first_bin_center` in older chute settings means the middle of the bin | `hardware` | Always on |
| Detection on a PC with an NVIDIA card | `hardware` | By the model file: `.onnx`, or `.rknn` for the Orange Pi |
| Rejected pieces to a real bin | `discard` | `machine.toml` |

**Not ours, so do not build it:** a full bin that passes a part on, such as 3 to
bag 1, 2 to bag 2 and the rest to Overig. The engine does this for set profiles
with Overig as the default category. Old profiles with `max_count` do not work.

**Left out on purpose:** our old way of letting one piece at a time through the
classification channel (test Basically's version first), and recording training
video (will be built for the training app). The old versions are in
`Bouwersbende/sorter-v2`, branch `dev`. Read them there, never copy whole files.

## Connecting to the engine

Pick the first way that works:

| Way | Use it to | Example |
|---|---|---|
| 1. Own file | Do something separate, such as web addresses | `sets/api.py`, loaded by `connect.add_routes` |
| 2. Subclass | Add to their class | `SetTracker(SetProgressTracker)` |
| 3. Override and call `super()` | Do something before or after their method | `RecordingChute` in `investigation/chute.py` |
| 4. A question in their code | Decide differently in the middle of a method | `connect.has_own_driver(...)` in `irl/config.py` |

Never copy a method of theirs to change a few lines in it: we would miss every
later improvement.

A connection takes these steps:

1. Write the feature in its folder here.
2. Add a function to `connect.py`. Import the feature inside that function.
3. Call it from the engine, in as few lines as possible.
4. Add that engine file to `TOUCHED_FILES` in `connect.py`. If the change does not
   call `connect`, put the word Bouwersbende in a comment next to it.
5. Add a test that goes through the engine, not only through our own function.

This is the whole change in the engine for `RecordingChute`:

```python
# software/sorter/backend/irl/config.py
irl_interface.chute = connect.chute_class()(...)   # was: Chute(...)
```

### The connection points

| In the engine (`software/sorter/backend`) | Calls in `connect.py` |
|---|---|
| `main.py` | `started`, `stopping`, `cameras_started`, `detection_runtime`, `before_first_movement` |
| `coordinator.py` | `set_tracker` |
| `server/api.py` | `add_routes` |
| `server/routers/bins.py` | `empties_bins`, `has_discard_bin` |
| `server/routers/chute.py`, `hardware_settings/chute.py` | `half_first_bin` |
| `utils/event.py` | `piece_changed` |
| `hardware/sorter_interface.py` | `motor_command` |
| `hardware/bus.py` | `usb_ids` |
| `classification/brickognize.py` | `brickognize_request` |
| `irl/config.py` | `chute_class`, `has_own_driver`, `configure_own_driver` |
| `subsystems/distribution/state_machine.py` | `positioning_class` |
| `subsystems/classification_channel/state_machine.py` | `classification_channel_class` |
| `subsystems/classification_channel/two_piece/channel_clear.py` | `aim_at_discard_bin` |

Changed without calling `connect.py`: `vision/ml/onnx.py` (NVIDIA first),
`pyproject.toml` and `uv.lock` (its package), one engine test, the menu in
`AppHeader.svelte`, and the firmware (our board and a longer step signal for it).

## Settings per machine

`machine.toml` is on the machine and not in Git. Keep a copy somewhere safe.
Restart the machine software after a change.

```toml
[servo]
fixed_closed_single_layer = true   # one layer, its flap fixed closed, no servos

[stepper_driver_uart]
chute = false                      # the chute has its own driver, such as a DM542

[discard]
enabled = true                     # default: on with a fixed flap, else off
accept_oversize = false            # true: the discard bin also takes too big pieces
```

- **Fixed flap:** only layer 1 can be used, and the discard bin cannot be off.
- **Discard bin:** choose it on the Sets page. Is it missing or full, then the
  machine holds the piece and asks for help.
- **Moving flaps later:** remove `fixed_closed_single_layer`. Rejected pieces then
  go to the bucket, unless `discard.enabled` is on.
- **Own chute driver:** set the microsteps in `machine.toml` equal to the switches
  on the driver, or every angle is wrong.

A new setting: read it in the feature's `settings.py` with `_switch`, which stops
start-up with a clear message for a wrong value. Then add it here.

## Pages

Our pages follow the frontend's own rules: read
`software/sorter/frontend/AGENTS.md` first. Use the existing components from
`$lib/components/ui`. Add a page to the menu in `lib/bouwersbende/nav.ts`. Our web
addresses start with `/api/bouwersbende/`.

## Tests

The backend tests, on Linux or WSL, from `software/sorter/backend`:

```sh
uv run pytest -q ../../bouwersbende/tests   # ours, a few seconds
uv run pytest -q                            # Basically's
```

The screen, from `software/sorter/frontend`:

```sh
pnpm run check
pnpm run build
```

Run all of them before a merge. **GitHub does not run our tests yet**, and runs
Basically's only for a pull request that changes their backend or Hive client.

- Tests never touch a real machine or its data: `tests/conftest.py` gives each
  test its own empty `machine.toml` and database.
- Never change a test of Basically's to make it pass, unless we chose that
  different behaviour. Then say so in the test and in the commit.
- Passing tests do not prove that a motor, flap, camera or the NVIDIA card works.
  Say clearly what was not tried on a machine.

## Firmware for the Pico 2 board

```sh
make -C software/bouwersbende/hardware/firmware
```

- This builds for a Pico 2 (RP2350). Use `PICO_BOARD=pico` for an older Pico.
- Check the pins in `hwcfg_pico2_custom.h` against the wiring. GP5 is the step pin
  of C2, so the LED ring that was also on GP5 is off.
- Never install firmware from the machine's firmware page: that is Basically's,
  for their board.

## Taking over Basically's updates

Once a month, on a branch of its own. `basically` is the Git remote for
`https://github.com/basicallysource/sorter-v2`.

```sh
git fetch basically
git log --oneline HEAD..basically/main      # what is new
git switch -c update-basically
git merge basically/main
```

1. **Before the merge,** explain each change in a line or two. Mark the ones in
   the files of the connection points, and those about the chute, flaps, bins,
   incidents or set progress.
2. **At a conflict,** take Basically's version and put our connection back in. For
   `uv.lock`: take theirs and run `uv lock`.
3. **Look for overlap.** Did Basically build something we have too? Then prefer
   theirs and remove ours.
4. **Check what we build on.** Compare the classes we subclass and the methods we
   override with the new version, also when all tests pass.
5. **Run all tests,** then try it on one machine with a few loose pieces, then
   with a real set.

See everything we changed outside this folder:

```sh
git diff --stat basically/main...HEAD -- . ':!software/bouwersbende'
```

## Releases

Machines install tags, never a branch. The update page only accepts these names:

- `sorter/canary/v0.4.16.1`: for the test machine
- `sorter/stable/v0.4.16.1`: for all machines, on the same commit once it works

The number is Basically's version plus our own count. Never edit code on a
machine: the next update would run into it.

## Before you say it is done

- [ ] The change is in this folder, or is a connection of a few lines
- [ ] `TOUCHED_FILES` and the tables above are up to date
- [ ] Without a setting, the machine works as before
- [ ] It fails the way rule 6 says
- [ ] All backend tests pass, and the screen checks if a page changed
- [ ] The message says what still has to be tried on a real machine
- [ ] No secrets, customer data or machine files are in the commit
