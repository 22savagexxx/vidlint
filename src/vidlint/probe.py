"""Reading the facts about a media file that upload specs care about."""

from __future__ import annotations

import json
import struct
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any


class ProbeError(RuntimeError):
    pass


@dataclass(frozen=True)
class VideoStream:
    codec: str
    width: int   # as displayed: rotation metadata is already applied
    height: int
    fps: float
    pixel_format: str
    interlaced: bool
    bitrate_kbps: float | None


@dataclass(frozen=True)
class AudioStream:
    codec: str
    sample_rate: int
    channels: int
    bitrate_kbps: float | None


@dataclass(frozen=True)
class Loudness:
    """EBU R128 measurements of the audio track. A field is None if ffmpeg did not report it."""

    integrated_lufs: float | None
    true_peak_db: float | None


@dataclass(frozen=True)
class MediaInfo:
    path: Path
    containers: frozenset[str]   # ffprobe reports a family, e.g. {"mov", "mp4", "m4a", ...}
    duration_s: float
    size_bytes: int
    video: VideoStream | None
    audio: AudioStream | None
    # True/False for MP4-family files, None where the question does not apply.
    faststart: bool | None
    # Filled in only by a deep check, which decodes the whole file.
    loudness: Loudness | None = None

    @property
    def size_mb(self) -> float:
        return self.size_bytes / (1024 * 1024)

    @property
    def aspect(self) -> float | None:
        return self.video.width / self.video.height if self.video and self.video.height else None


def _kbps(raw: Any) -> float | None:
    try:
        return int(raw) / 1000
    except (TypeError, ValueError):
        return None


def _fps(stream: dict[str, Any]) -> float:
    for key in ("avg_frame_rate", "r_frame_rate"):
        try:
            value = Fraction(stream.get(key, "0/0"))
        except (ValueError, ZeroDivisionError):
            continue
        if value > 0:
            return float(value)
    return 0.0


def _rotation(stream: dict[str, Any]) -> int:
    for side_data in stream.get("side_data_list", []):
        if "rotation" in side_data:
            return int(side_data["rotation"])
    return int(stream.get("tags", {}).get("rotate", 0) or 0)


def parse_probe(data: dict[str, Any], path: Path, size_bytes: int, faststart: bool | None) -> MediaInfo:
    """Build a MediaInfo from ffprobe's JSON. Separate from the subprocess call so it can be tested."""
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    # A cover image is reported as a video stream; it is not the video.
    raw_video = next(
        (s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")),
        None,
    )
    raw_audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    video = None
    if raw_video:
        width, height = int(raw_video.get("width", 0)), int(raw_video.get("height", 0))
        if abs(_rotation(raw_video)) % 180 == 90:
            width, height = height, width
        video = VideoStream(
            codec=raw_video.get("codec_name", "unknown"),
            width=width,
            height=height,
            fps=_fps(raw_video),
            pixel_format=raw_video.get("pix_fmt", "unknown"),
            interlaced=raw_video.get("field_order", "progressive") not in ("progressive", "unknown"),
            bitrate_kbps=_kbps(raw_video.get("bit_rate")),
        )
    audio = None
    if raw_audio:
        audio = AudioStream(
            codec=raw_audio.get("codec_name", "unknown"),
            sample_rate=int(raw_audio.get("sample_rate", 0) or 0),
            channels=int(raw_audio.get("channels", 0) or 0),
            bitrate_kbps=_kbps(raw_audio.get("bit_rate")),
        )
    return MediaInfo(
        path=path,
        containers=frozenset(fmt.get("format_name", "").split(",")) - {""},
        duration_s=float(fmt.get("duration", 0) or 0),
        size_bytes=size_bytes,
        video=video,
        audio=audio,
        faststart=faststart,
    )


def moov_before_mdat(path: Path) -> bool | None:
    """Whether an MP4/MOV file has its index (moov) ahead of the media data (mdat).

    A player can start such a file before it has finished downloading. Returns
    None if the file is not laid out as ISO BMFF boxes.
    """
    with path.open("rb") as handle:
        position, size = 0, path.stat().st_size
        seen_box = False
        while position + 8 <= size:
            handle.seek(position)
            length, kind = struct.unpack(">I4s", handle.read(8))
            if length == 1:  # 64-bit box size follows the header
                (length,) = struct.unpack(">Q", handle.read(8))
            elif length == 0:  # box runs to the end of the file
                length = size - position
            if not kind.isalnum() or length < 8:
                return None if not seen_box else False
            seen_box = True
            if kind == b"moov":
                return True
            if kind == b"mdat":
                return False
            position += length
    return None


def probe(path: Path | str) -> MediaInfo:
    path = Path(path)
    if not path.is_file():
        raise ProbeError(f"{path}: no such file")
    command = ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    except FileNotFoundError:
        raise ProbeError("ffprobe was not found on PATH; install FFmpeg") from None
    except subprocess.TimeoutExpired:
        raise ProbeError(f"{path}: ffprobe timed out") from None
    if completed.returncode != 0:
        detail = completed.stderr.strip().splitlines()[-1:] or ["unreadable file"]
        raise ProbeError(f"{path}: {detail[0]}")
    info = parse_probe(json.loads(completed.stdout), path, path.stat().st_size, None)
    if info.video is None and info.audio is None:
        raise ProbeError(f"{path}: no audio or video streams")
    if info.containers & {"mp4", "mov"}:
        info = parse_probe(json.loads(completed.stdout), path, info.size_bytes, moov_before_mdat(path))
    return info
