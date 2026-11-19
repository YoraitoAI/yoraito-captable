"""Every test gets its own data folder, so no test reads or writes the user's ~/.yoraito."""

import pytest


@pytest.fixture(autouse=True)
def yoraito_home(tmp_path, monkeypatch):
    home = tmp_path / "yoraito-home"
    monkeypatch.setenv("YORAITO_HOME", str(home))
    return home
