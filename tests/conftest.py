from __future__ import annotations

import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from vidlint.probe import AudioStream, MediaInfo, VideoStream

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def pytest_collection_modifyitems(items):
    if HAVE_FFMPEG:
        return
    skip = pytest.mark.skip(reason="ffmpeg/ffprobe not installed")
    for item in items:
        if "ffmpeg" in item.keywords:
            item.add_marker(skip)


def good_reel(**changes) -> MediaInfo:
    """A file that passes every bundled profile; tests break one thing at a time."""
    info = MediaInfo(
        path=Path("clip.mp4"),
        containers=frozenset({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}),
        duration_s=30.0,
        size_bytes=20 * 1024 * 1024,
        video=VideoStream("h264", 1080, 1920, 30.0, "yuv420p", False, 5000.0),
        audio=AudioStream("aac", 48000, 2, 128.0),
        faststart=True,
    )
    video = {k[2:]: v for k, v in changes.items() if k.startswith("v_")}
    audio = {k[2:]: v for k, v in changes.items() if k.startswith("a_")}
    rest = {k: v for k, v in changes.items() if not k.startswith(("v_", "a_"))}
    if video:
        rest["video"] = replace(info.video, **video)
    if audio:
        rest["audio"] = replace(info.audio, **audio)
    return replace(info, **rest)


def make_clip(path: Path, *, size="640x360", seconds=4, vcodec="libx264", acodec="aac", extra=()) -> Path:
    command = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=30",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
        "-t", str(seconds), "-c:v", vcodec, "-pix_fmt", "yuv420p", "-c:a", acodec, *extra, str(path),
    ]
    subprocess.run(command, check=True)
    return path


@pytest.fixture(scope="session")
def clips(tmp_path_factory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("clips")
    return {
        "plain": make_clip(folder / "plain.mp4"),
        "webm": make_clip(folder / "tall.webm", size="2160x3840", vcodec="libvpx-vp9", acodec="libopus", extra=("-b:v", "1M")),
        "ready": make_clip(folder / "ready.mp4", extra=("-movflags", "+faststart")),
        "heavy": make_clip(
            folder / "heavy.mp4", size="1280x720", seconds=6,
            extra=("-vf", "noise=alls=12:allf=t", "-crf", "10", "-preset", "ultrafast", "-movflags", "+faststart"),
        ),
    }
