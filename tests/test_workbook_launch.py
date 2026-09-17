"""The double-click launcher runs under pythonw without console streams."""
from __future__ import annotations

import sys

import uvicorn

from workbook_studio import launch


def test_launcher_configures_uvicorn_without_console_streams(monkeypatch):
    class ServerWithoutNetworkLoop:
        def __init__(self, config):
            self.config = config

        def run(self, *, sockets):
            assert sockets
            assert self.config.use_colors is False

    class NoBrowserThread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            pass

    monkeypatch.setattr(launch, "_already_running", lambda port: False)
    monkeypatch.setattr(launch.threading, "Thread", NoBrowserThread)
    monkeypatch.setattr(uvicorn, "Server", ServerWithoutNetworkLoop)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    launch.main()
