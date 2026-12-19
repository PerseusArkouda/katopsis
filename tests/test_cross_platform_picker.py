from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

from katopsis.ui import server


def test_pick_folder_dialog_macos_uses_osascript(tmp_path: Path) -> None:
    fake_proc = subprocess.CompletedProcess(
        args=["osascript"],
        returncode=0,
        stdout=f"{tmp_path}/\n",
        stderr="",
    )
    with (
        patch.object(server.sys, "platform", "darwin"),
        patch.object(server.subprocess, "run", return_value=fake_proc) as mock_run,
    ):
        result = server._pick_folder_dialog(str(tmp_path))

    assert result == str(tmp_path)
    cmd = mock_run.call_args.args[0]
    assert cmd[0] == "osascript"
    assert "choose folder" in cmd[2]


def test_pick_folder_dialog_linux_uses_zenity(tmp_path: Path) -> None:
    fake_proc = subprocess.CompletedProcess(
        args=["zenity"],
        returncode=0,
        stdout="/home/user/repo\n",
        stderr="",
    )
    with (
        patch.object(server.sys, "platform", "linux"),
        patch.object(server.shutil, "which", side_effect=lambda x: "/usr/bin/zenity" if x == "zenity" else None),
        patch.object(server.subprocess, "run", return_value=fake_proc) as mock_run,
    ):
        result = server._pick_folder_dialog(str(tmp_path))

    assert result == "/home/user/repo"
    cmd = mock_run.call_args.args[0]
    assert cmd[:3] == ["zenity", "--file-selection", "--directory"]


def test_pick_folder_dialog_linux_falls_back_to_kdialog(tmp_path: Path) -> None:
    fake_proc = subprocess.CompletedProcess(
        args=["kdialog"],
        returncode=0,
        stdout="/home/user/kde-repo\n",
        stderr="",
    )
    with (
        patch.object(server.sys, "platform", "linux"),
        patch.object(server.shutil, "which", side_effect=lambda x: "/usr/bin/kdialog" if x == "kdialog" else None),
        patch.object(server.subprocess, "run", return_value=fake_proc) as mock_run,
    ):
        result = server._pick_folder_dialog(str(tmp_path))

    assert result == "/home/user/kde-repo"
    cmd = mock_run.call_args.args[0]
    assert cmd[:2] == ["kdialog", "--getexistingdirectory"]
