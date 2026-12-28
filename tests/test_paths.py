from __future__ import annotations

import sys
from pathlib import Path

from src.utils import paths


def test_get_ffmpeg_finds_local_tool_dir() -> None:
    ffmpeg_path = paths.get_ffmpeg_path()
    ffprobe_path = paths.get_ffprobe_path()
    assert ffmpeg_path is not None and ffmpeg_path.is_file()
    assert ffmpeg_path.name.lower() == "ffmpeg.exe"
    assert ffprobe_path is not None and ffprobe_path.is_file()


def test_get_ffmpeg_prefers_custom_path(tmp_path: Path) -> None:
    custom_dir = tmp_path / "custom_ff"
    custom_dir.mkdir()
    fake_exe = custom_dir / "ffmpeg.exe"
    fake_exe.write_bytes(b"fake")

    assert paths.get_ffmpeg_dir(str(fake_exe)) == custom_dir
    assert paths.get_ffmpeg_dir(str(custom_dir)) == custom_dir


def test_get_ffmpeg_uses_meipass_when_frozen(monkeypatch, tmp_path: Path) -> None:
    meipass = tmp_path / "_meipass"
    bundled_tool = meipass / "tool"
    bundled_tool.mkdir(parents=True)
    (bundled_tool / "ffmpeg.exe").write_bytes(b"fake")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "app.exe"))

    assert paths.get_ffmpeg_dir() == bundled_tool
    assert paths.get_style_path("dark").name == "dark.qss"
    assert paths.get_style_path("light").name == "light.qss"


def test_get_ffmpeg_falls_back_to_exe_dir_when_frozen(monkeypatch, tmp_path: Path) -> None:
    exe_dir = tmp_path / "dist_app"
    tool_dir = exe_dir / "tool"
    tool_dir.mkdir(parents=True)
    (tool_dir / "ffmpeg.exe").write_bytes(b"fake")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "empty_meipass"), raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "YTMusicDesktop.exe"))

    assert paths.get_ffmpeg_dir() == tool_dir


def test_get_deno_path_finds_local_tool_dir() -> None:
    deno_path = paths.get_deno_path()
    assert deno_path is not None and deno_path.is_file()
    assert deno_path.name.lower() == "deno.exe"


def test_get_deno_path_prefers_meipass_then_exe_dir_when_frozen(monkeypatch, tmp_path: Path) -> None:
    meipass = tmp_path / "_meipass"
    bundled_tool = meipass / "tool"
    bundled_tool.mkdir(parents=True)
    bundled_deno = bundled_tool / "deno.exe"
    bundled_deno.write_bytes(b"fake")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "app.exe"))
    assert paths.get_deno_path() == bundled_deno

    exe_dir = tmp_path / "dist_app"
    exe_tool = exe_dir / "tool"
    exe_tool.mkdir(parents=True)
    exe_deno = exe_tool / "deno.exe"
    exe_deno.write_bytes(b"fake")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "empty_meipass"), raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "YTMusicDesktop.exe"))
    assert paths.get_deno_path() == exe_deno


def test_get_deno_path_falls_back_to_system_path(monkeypatch, tmp_path: Path) -> None:
    system_deno = tmp_path / "sys_deno.exe"
    system_deno.write_bytes(b"fake")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "empty_meipass"), raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "app.exe"))
    monkeypatch.setattr(paths.shutil, "which", lambda name: str(system_deno) if name == "deno" else None)

    assert paths.get_deno_path() == system_deno.resolve()
