"""The Windows installer must launch the Node CLI through its .cmd shim."""
from __future__ import annotations

from types import SimpleNamespace

from scripts import prepare_icons


def test_svgo_uses_resolved_windows_command(tmp_path, monkeypatch):
    requested = []
    calls = []
    monkeypatch.setattr(prepare_icons, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(prepare_icons.shutil, "which", lambda name: (
        requested.append(name) or r"C:\nodejs\npx.cmd"
    ))
    monkeypatch.setattr(prepare_icons.subprocess, "run", lambda argv, **kwargs: (
        calls.append((argv, kwargs))
    ))

    assert prepare_icons.run_svgo(tmp_path / "in", tmp_path / "out")
    assert requested == ["npx.cmd"]
    assert calls[0][0][0] == r"C:\nodejs\npx.cmd"


def test_svgo_launch_failure_falls_back_to_unoptimized_icons(tmp_path, monkeypatch):
    monkeypatch.setattr(prepare_icons, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(prepare_icons.shutil, "which", lambda name: r"C:\nodejs\npx.cmd")

    def unavailable(*args, **kwargs):
        raise FileNotFoundError("Windows command could not launch")

    monkeypatch.setattr(prepare_icons.subprocess, "run", unavailable)
    assert not prepare_icons.run_svgo(tmp_path / "in", tmp_path / "out")
