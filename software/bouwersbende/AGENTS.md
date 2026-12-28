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

Nothing has been moved yet. The old versions are in `Bouwersbende/sorter-v2`,
branch `dev`.

| Feature | Folder | Status |
|---|---|---|
| Count pieces by hand | `sets` | To move |
| Save, load and reset runs | `sets` | To move |
| Pieces to move into the bags, empty bins for a retry | `sets` | To move, together with Basically's "sent back" |
| BrickLink list of missing parts | `sets` | To move |
| Full bins pass a part on: 3 to bag 1, 2 to bag 2, the rest to Overig | `sets` | Nothing to move: Basically does this for set profiles (`program` with kits, Overig as `default`). We make new profiles; old ones with `max_count` do not work here |
| Investigation page: video and trace per piece | `investigation` | To move |
| Pico 2 board, firmware build and USB detection | `hardware` | To move |
| External chute driver, with a slower step signal | `hardware` | To move, setting per machine |
| Fixed closed flap without servos | `hardware` | To move, setting per machine |
| Chute angle of the first bin | `hardware` | To move, offer to Basically |
| Rejected pieces to a real discard bin | `discard` | To move, setting per machine: off once a machine has moving flaps |

Later or undecided:

- One piece at a time on the classification channel: test Basically's version first.
- Detection on a PC with an NVIDIA card: only if a machine runs on a PC.
- Training video: will be built again for the training app.

## Tests

From `software`:

```sh
python -m unittest discover -s bouwersbende/tests -t .
```
