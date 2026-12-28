# Bouwersbende code

Everything Bouwersbende adds to the sorter lives here. `software/sorter` and
`software/firmware` are Basically's; we leave those alone so that their updates
keep merging.

## Rules

1. New code goes in this folder, in the folder of its feature.
2. Our code may import the engine. The engine only imports `connect.py`.
3. Change a Basically file only for a connection point: one or two lines that
   call `connect.py`. List the file in `connect.TOUCHED_FILES`; a test checks this.
4. Need a different decision in the engine? First see whether it can be a setting
   or a change Basically wants too.
5. A failing extra (`sets`, `investigation`) must never stop the sorting.
   `discard` and `hardware` must stop the machine safely instead.
6. What differs per machine goes in that machine's `machine.toml`, never in code.

## Ways to connect, simplest first

| We want to | How |
|---|---|
| Add something | Subclass their class, create it in `connect.py` |
| Do something extra | Override the method and call `super()` |
| Add web addresses | Our own router, loaded through `connect.py` |
| Decide differently | One question in their code that calls `connect.py` |

## Features

| Feature | Folder | Off or on |
|---|---|---|
| Count pieces by hand; save, load and reset runs | `sets` | Always on |
| Pieces to move into the bags, empty bins for a retry, BrickLink list | `sets` | Always on |
| Investigation page: video and trace per piece | `investigation` | Always on |
| Pico 2 board: firmware and USB detection | `hardware` | By the firmware on the board |
| Chute with its own step/dir driver | `hardware` | Setting per machine |
| Fixed closed flap, without servos | `hardware` | Setting per machine |
| Middle of the first bin in older chute settings | `hardware` | Always on; offer to Basically |
| Detection on a PC with an NVIDIA card | `hardware` | By the model file: `.onnx` or `.rknn` |
| Rejected pieces to a real discard bin | `discard` | Setting per machine |

The pages are in `software/sorter/frontend/src/routes/bouwersbende`, their parts
in `software/sorter/frontend/src/lib/bouwersbende`.

Basically already does this: a full bin passes a part on, 3 to bag 1, 2 to bag 2
and the rest to Overig. It needs a set profile (`program` with kits, Overig as
`default`). Old profiles with `max_count` do not work here.

Later:

- One piece at a time on the classification channel: test Basically's version first.
- Training video: will be built again for the training app.

## Settings per machine

In that machine's `machine.toml`. Leave them out and the machine works the way
Basically made it. Restart after a change.

```toml
[servo]
fixed_closed_single_layer = true   # one layer, its flap fixed closed, no servos

[stepper_driver_uart]
chute = false                      # the chute has its own driver, such as a DM542

[discard]
enabled = true                     # default: on with a fixed flap, else off
accept_oversize = false            # the discard bin also takes too big pieces
```

Choose the discard bin on the Sets page. Without a usable discard bin the machine
holds the piece and asks for help. Once a machine has moving flaps: remove
`fixed_closed_single_layer`, and rejected pieces go to the bucket again.

## Firmware for the Pico 2 board

```sh
make -C software/bouwersbende/hardware/firmware
```

This builds for a Pico 2 (RP2350). Use `PICO_BOARD=pico` for an older Pico. Check
the pins in `hwcfg_pico2_custom.h` against the wiring first. Do not install
firmware from the machine's firmware page: that is Basically's, for their board.

## Tests

From `software/sorter/backend`:

```sh
uv run pytest ../../bouwersbende/tests tests
```
