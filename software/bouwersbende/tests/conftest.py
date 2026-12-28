"""Our tests use the engine's modules, and never the machine's own data."""

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2] / "sorter" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


@pytest.fixture(autouse=True)
def own_data(tmp_path, monkeypatch):
    monkeypatch.setenv("SET_PROGRESS_SAVES_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("LOCAL_STATE_DB_PATH", str(tmp_path / "local_state.sqlite"))
    monkeypatch.setenv("MACHINE_SPECIFIC_PARAMS_PATH", str(tmp_path / "machine.toml"))
    from bouwersbende.investigation import recorder

    monkeypatch.setattr(recorder, "enabled", True)
    return tmp_path
