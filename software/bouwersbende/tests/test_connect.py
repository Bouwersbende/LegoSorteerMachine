import unittest
from pathlib import Path
from unittest.mock import MagicMock

from bouwersbende import connect

REPO = Path(__file__).resolve().parents[3]
SKIP = {"node_modules", ".venv", "__pycache__", ".svelte-kit", "build"}


def files_that_use_us() -> set[str]:
    found = set()
    for path in (REPO / "software" / "sorter").rglob("*.py"):
        if SKIP.isdisjoint(path.parts) and "bouwersbende" in path.read_text(encoding="utf-8"):
            found.add(path.relative_to(REPO).as_posix())
    return found


class ConnectTest(unittest.TestCase):
    def test_every_touched_file_is_listed(self):
        self.assertEqual(files_that_use_us(), set(connect.TOUCHED_FILES))

    def test_started_logs(self):
        gc = MagicMock()
        connect.started(gc)
        gc.logger.info.assert_called_once()


if __name__ == "__main__":
    unittest.main()
