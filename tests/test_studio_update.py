"""After an update, Studio never keeps running its old program by accident."""
from __future__ import annotations

import subprocess

import uvicorn

from workbook_studio import code_version as versions
from workbook_studio import launch
from test_workbook_webapp import request, running_app


def test_the_page_learns_when_the_program_on_disk_changed(tmp_path, monkeypatch):
    with running_app(tmp_path / "books") as base:
        status, session = request(base, "/api/session")
        assert status == 200 and session["version"] and session["outdated"] is False
        monkeypatch.setattr(versions, "code_version", lambda: "updated-on-disk")
        assert request(base, "/api/session")[1]["outdated"] is True


def test_restart_starts_the_new_studio_in_place_of_this_one(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **options: started.append(args))
    with running_app(tmp_path / "books") as base:
        token = request(base, "/api/session")[1]["token"]
        assert request(base, "/api/restart", method="POST")[0] == 403
        status, _ = request(base, "/api/restart", method="POST", token=token, data={})
    assert status == 200
    assert started and started[0][1:] == ["-m", "workbook_studio.launch", "--replace",
                                          "--no-browser"]


class _Server:
    ran = False

    def __init__(self, config):
        pass

    def run(self, *, sockets):
        _Server.ran = True


class _NoThread:
    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        pass


def _launch(monkeypatch, running_version):
    stopped, opened = [], []
    _Server.ran = False
    monkeypatch.setattr(launch, "_already_running", lambda port: True)
    monkeypatch.setattr(launch, "_session", lambda port, timeout=2.0: {
        "app": "workbook-studio", "token": "t", **({"version": running_version}
                                                   if running_version else {})})
    monkeypatch.setattr(launch, "_stop_old", lambda port, session: stopped.append(session) or True)
    monkeypatch.setattr(launch.webbrowser, "open", opened.append)
    monkeypatch.setattr(launch.threading, "Thread", _NoThread)
    monkeypatch.setattr(uvicorn, "Server", _Server)
    monkeypatch.setattr(versions, "code_version", lambda: "new")
    launch.main([])
    return stopped, opened


def test_the_desktop_icon_replaces_an_old_studio_left_running(monkeypatch):
    stopped, opened = _launch(monkeypatch, "old")
    assert stopped and _Server.ran and opened == []
    stopped, opened = _launch(monkeypatch, None)       # a Studio from before versions existed
    assert stopped and _Server.ran


def test_the_desktop_icon_reopens_a_current_studio(monkeypatch):
    stopped, opened = _launch(monkeypatch, "new")
    assert not stopped and not _Server.ran and opened == ["http://127.0.0.1:8765/"]
