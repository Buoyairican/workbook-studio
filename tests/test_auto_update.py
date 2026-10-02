"""Opening Studio pulls the newest version from GitHub, only when that is safe."""
from __future__ import annotations

import subprocess

import pytest

from workbook_studio import auto_update, launch


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def copies(tmp_path, monkeypatch):
    """A "GitHub" repository, a person's PC copy of it, and a second copy to publish from."""
    github, pc, dev = tmp_path / "github.git", tmp_path / "pc", tmp_path / "dev"
    _git(tmp_path, "init", "--bare", "-b", "master", str(github))
    _git(tmp_path, "clone", str(github), str(dev))
    _git(dev, "config", "user.email", "dev@example.com")
    _git(dev, "config", "user.name", "Dev")
    (dev / "studio.py").write_text("version = 1\n", encoding="utf-8")
    (dev / ".gitignore").write_text("book/\n", encoding="utf-8")
    _git(dev, "add", ".")
    _git(dev, "commit", "-m", "first")
    _git(dev, "push", "-u", "origin", "master")
    _git(tmp_path, "clone", str(github), str(pc))
    _git(pc, "config", "user.email", "pc@example.com")
    _git(pc, "config", "user.name", "PC")
    monkeypatch.delenv("WORKBOOK_STUDIO_NO_UPDATE")
    monkeypatch.setattr(auto_update, "ROOT", pc)
    monkeypatch.setattr(auto_update, "RECORD", pc / ".studio-update.json")
    monkeypatch.setattr(auto_update, "OFF_SWITCH", pc / "no-auto-update.txt")
    installed = []
    monkeypatch.setattr(auto_update, "_install_new_packages",
                        lambda changed: installed.append(changed) or [])
    return github, pc, dev, installed


def _publish(dev, name="studio.py", text="version = 2\n"):
    (dev / name).write_text(text, encoding="utf-8")
    _git(dev, "add", ".")
    _git(dev, "commit", "-m", "update")
    _git(dev, "push")


def test_an_up_to_date_studio_just_opens(copies):
    assert auto_update.update()["state"] == "current"
    assert auto_update.recent() is None                   # nothing to tell


def test_a_new_version_on_github_is_pulled_and_books_are_untouched(copies):
    _, pc, dev, installed = copies
    (pc / "book").mkdir()
    (pc / "book" / "my-book.json").write_text("{}", encoding="utf-8")
    _publish(dev)
    result = auto_update.update()
    assert result["state"] == "updated" and result["changes"] == 1
    assert (pc / "studio.py").read_text(encoding="utf-8") == "version = 2\n"
    assert (pc / "book" / "my-book.json").read_text(encoding="utf-8") == "{}"
    assert installed == [["studio.py"]]
    assert auto_update.recent()["message"] == "Studio updated itself to the newest version."


def test_new_packages_are_installed_with_the_update(monkeypatch):
    ran = []
    monkeypatch.setattr(auto_update, "_run", lambda command, timeout: ran.append(command) or (0, ""))
    assert auto_update._install_new_packages(["requirements-studio.txt", "package.json"]) == []
    assert any("pip" in command for command in ran)
    assert ["npm", "install"] in ran
    assert any("scripts/prepare_icons.py" in command for command in ran)
    assert auto_update._install_new_packages(["workbook_studio/webapp.py"]) == []
    assert len(ran) == 3                                  # nothing to install for code alone


def test_a_failed_package_install_asks_for_the_installer(monkeypatch):
    monkeypatch.setattr(auto_update, "_run", lambda command, timeout: (1, "no network"))
    warnings = auto_update._install_new_packages(["requirements-studio.txt"])
    assert warnings == ["Its new Python packages could not be installed."]


def test_files_changed_on_this_pc_are_never_overwritten(copies):
    _, pc, dev, _ = copies
    (pc / "studio.py").write_text("version = 'mine'\n", encoding="utf-8")
    _publish(dev)
    result = auto_update.update()
    assert result["state"] == "blocked" and result["files"] == ["studio.py"]
    assert (pc / "studio.py").read_text(encoding="utf-8") == "version = 'mine'\n"
    assert "Ask Claude" in auto_update.recent()["message"]


def test_a_copy_with_its_own_commits_is_not_updated(copies):
    _, pc, dev, _ = copies
    (pc / "extra.py").write_text("x = 1\n", encoding="utf-8")
    _git(pc, "add", ".")
    _git(pc, "commit", "-m", "local")
    _publish(dev)
    assert auto_update.update()["state"] == "blocked"
    assert not (pc / "studio.py").read_text(encoding="utf-8").endswith("2\n")


def test_studio_opens_as_it_is_when_github_cannot_be_reached(copies):
    github, pc, dev, _ = copies
    _publish(dev)
    _git(pc, "remote", "set-url", "origin", str(github) + "-missing")
    assert auto_update.update()["state"] == "skipped"
    assert auto_update.recent() is None


def test_updates_can_be_switched_off(copies):
    _, pc, dev, _ = copies
    _publish(dev)
    (pc / "no-auto-update.txt").write_text("", encoding="utf-8")
    assert auto_update.update()["state"] == "skipped"
    assert (pc / "studio.py").read_text(encoding="utf-8") == "version = 1\n"


def test_the_icon_starts_the_new_version_after_updating(monkeypatch):
    started = []
    monkeypatch.setattr(auto_update, "update", lambda: {"state": "updated"})
    monkeypatch.setattr(subprocess, "Popen", lambda args, **options: started.append(args))
    monkeypatch.setattr(launch, "_already_running",
                        lambda port: pytest.fail("the old launcher must stop after updating"))
    monkeypatch.delenv("WORKBOOK_STUDIO_NO_UPDATE")
    launch.main([])
    assert started and started[0][1:] == ["-m", "workbook_studio.launch", "--no-update"]


def test_the_studio_window_hears_about_the_update(tmp_path, monkeypatch):
    from test_workbook_webapp import request, running_app

    record = tmp_path / ".studio-update.json"
    monkeypatch.setattr(auto_update, "RECORD", record)
    record.write_text('{"state": "updated", "message": "Studio updated itself to the newest '
                      'version.", "at": %f}' % __import__("time").time(), encoding="utf-8")
    with running_app(tmp_path / "books") as base:
        session = request(base, "/api/session")[1]
    assert session["update"]["message"] == "Studio updated itself to the newest version."
