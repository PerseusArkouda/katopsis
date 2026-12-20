from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolate_katopsis_data_dir(
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ensure tests never read or modify the user's real katopsis_data directory."""
    data_dir = tmp_path_factory.mktemp("katopsis_data")
    monkeypatch.setenv("KATOPSIS_DATA_DIR", str(data_dir))
