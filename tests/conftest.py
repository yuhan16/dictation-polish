import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture(autouse=True)
def isolated_config_dir(tmp_path, monkeypatch):
    """Every test gets its own config folder."""
    monkeypatch.setenv("DICTATION_POLISH_HOME", str(tmp_path / "config"))
    return tmp_path / "config"
