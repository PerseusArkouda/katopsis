from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_katopsis_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure tests never read or modify the user's real katopsis_data directory."""
    monkeypatch.setenv("KATOPSIS_DATA_DIR", str(tmp_path / "katopsis_data"))
