"""Settings for every test."""
import pytest


@pytest.fixture(autouse=True)
def _no_real_updates(monkeypatch):
    # Tests start the launcher; it must never pull this repository from GitHub.
    monkeypatch.setenv("WORKBOOK_STUDIO_NO_UPDATE", "1")
