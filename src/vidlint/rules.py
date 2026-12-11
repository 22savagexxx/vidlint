"""One small function per spec key.

Each rule takes the probed file and the value from the profile and returns a
message if the file breaks the rule, or None. `RULES` maps profile keys to
rules, so a profile can only say things there is a check for.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from vidlint.probe import MediaInfo

# How far a measured value may stray before it counts, to absorb rounding in
# containers (a "30 fps" file is often 29.97, a 60 s file 60.02).
FPS_TOLERANCE = 0.01
DURATION_TOLERANCE = 0.05
ASPECT_TOLERANCE = 0.01
OPEN_ASPECT_LOW = 0.02


@dataclass(frozen=True)
class Finding:
    key: str
    severity: str   # "error" (the platform rejects it) or "warning" (it advises against it)
    message: str


Rule = Callable[[MediaInfo, Any], str | None]
RULES: dict[str, Rule] = {}
# Rules that need a measurement pass over the whole file (see deep.py).
DEEP_KEYS = frozenset({"loudness_lufs", "max_true_peak_db"})


def rule(key: str) -> Callable[[Rule], Rule]:
    def register(function: Rule) -> Rule:
        RULES[key] = function
        return function

    return register


def ratio(value: Any) -> float:
    """Accept 0.5625, "9:16" or "9/16"."""
    if isinstance(value, str):
        return float(Fraction(value.replace(":", "/")))
    return float(value)


def _fmt_ratio(value: float) -> str:
    common = {"9:16": 9 / 16, "4:5": 4 / 5, "1:1": 1.0, "16:9": 16 / 9, "4:3": 4 / 3}
    for label, number in common.items():
        if abs(value - number) < ASPECT_TOLERANCE:
            return label
    return f"{value:.2f}:1"


@rule("containers")
def containers(info: MediaInfo, allowed: list[str]) -> str | None:
    if info.containers & set(allowed):
        return None
    return f"container is {'/'.join(sorted(info.containers)) or 'unknown'}, expected {' or '.join(allowed)}"


@rule("faststart")
def faststart(info: MediaInfo, wanted: bool) -> str | None:
    if wanted and info.faststart is False:
        return "moov atom is at the end of the file, so playback cannot start until the upload is complete"
    return None


@rule("has_audio")
def has_audio(info: MediaInfo, wanted: bool) -> str | None:
    return "file has no audio track" if wanted and info.audio is None else None


@rule("video_codecs")
def video_codecs(info: MediaInfo, allowed: list[str]) -> str | None:
    if info.video and info.video.codec not in allowed:
        return f"video codec is {info.video.codec}, expected {' or '.join(allowed)}"
    return None


@rule("audio_codecs")
def audio_codecs(info: MediaInfo, allowed: list[str]) -> str | None:
    if info.audio and info.audio.codec not in allowed:
        return f"audio codec is {info.audio.codec}, expected {' or '.join(allowed)}"
    return None


@rule("progressive")
def progressive(info: MediaInfo, wanted: bool) -> str | None:
    return "video is interlaced, expected progressive scan" if wanted and info.video and info.video.interlaced else None


@rule("chroma")
def chroma(info: MediaInfo, wanted: str) -> str | None:
    if not info.video or wanted != "4:2:0":
        return None
    if info.video.pixel_format.startswith(("yuv420", "yuvj420", "nv12", "nv21", "p010")):
        return None
    return f"pixel format is {info.video.pixel_format}, expected 4:2:0 chroma subsampling"


@rule("fps")
def fps(info: MediaInfo, bounds: list[float]) -> str | None:
    if not info.video or not info.video.fps:
        return None
    low, high = bounds
    if low - FPS_TOLERANCE <= info.video.fps <= high + FPS_TOLERANCE:
        return None
    return f"frame rate is {info.video.fps:.2f} fps, expected {low:g} to {high:g}"


@rule("max_width")
def max_width(info: MediaInfo, limit: int) -> str | None:
    if info.video and info.video.width > limit:
        return f"width is {info.video.width} px, maximum is {limit}"
    return None


@rule("max_height")
def max_height(info: MediaInfo, limit: int) -> str | None:
    if info.video and info.video.height > limit:
        return f"height is {info.video.height} px, maximum is {limit}"
    return None


@rule("max_short_side")
def max_short_side(info: MediaInfo, limit: int) -> str | None:
    if info.video and min(info.video.width, info.video.height) > limit:
        return f"resolution is {info.video.width}x{info.video.height}, maximum is {limit}p"
    return None


@rule("aspect")
def aspect(info: MediaInfo, bounds: list[Any]) -> str | None:
    if info.aspect is None:
        return None
    low, high = ratio(bounds[0]), ratio(bounds[1])
    if low - ASPECT_TOLERANCE <= info.aspect <= high + ASPECT_TOLERANCE:
        return None
    if abs(low - high) < ASPECT_TOLERANCE:
        expected = _fmt_ratio(low)
    elif low <= OPEN_ASPECT_LOW:   # a profile writes "1:100" to mean "no lower bound"
        expected = f"{_fmt_ratio(high)} or taller"
    else:
        expected = f"between {_fmt_ratio(low)} and {_fmt_ratio(high)}"
    return f"aspect ratio is {_fmt_ratio(info.aspect)} ({info.video.width}x{info.video.height}), expected {expected}"


@rule("max_video_bitrate_kbps")
def max_video_bitrate(info: MediaInfo, limit: float) -> str | None:
    if info.video and info.video.bitrate_kbps and info.video.bitrate_kbps > limit:
        return f"video bitrate is {info.video.bitrate_kbps / 1000:.1f} Mbps, maximum is {limit / 1000:g}"
    return None


@rule("max_audio_sample_rate")
def max_audio_sample_rate(info: MediaInfo, limit: int) -> str | None:
    if info.audio and info.audio.sample_rate > limit:
        return f"audio sample rate is {info.audio.sample_rate} Hz, maximum is {limit}"
    return None


@rule("audio_sample_rate")
def audio_sample_rate(info: MediaInfo, wanted: int) -> str | None:
    if info.audio and info.audio.sample_rate != wanted:
        return f"audio sample rate is {info.audio.sample_rate} Hz, expected {wanted}"
    return None


@rule("max_audio_channels")
def max_audio_channels(info: MediaInfo, limit: int) -> str | None:
    if info.audio and info.audio.channels > limit:
        return f"audio has {info.audio.channels} channels, maximum is {limit}"
    return None


@rule("duration")
def duration(info: MediaInfo, bounds: list[float]) -> str | None:
    low, high = bounds
    if info.duration_s < low - DURATION_TOLERANCE:
        return f"duration is {info.duration_s:.1f} s, minimum is {low:g}"
    if info.duration_s > high + DURATION_TOLERANCE:
        return f"duration is {info.duration_s:.1f} s, maximum is {high:g}"
    return None


@rule("max_size_mb")
def max_size_mb(info: MediaInfo, limit: float) -> str | None:
    if info.size_mb > limit:
        return f"file is {info.size_mb:.1f} MB, maximum is {limit:g}"
    return None


# Deep rules read measurements added by deep.measure(); without them they pass.

@rule("loudness_lufs")
def loudness_lufs(info: MediaInfo, bounds: list[float]) -> str | None:
    measured = info.loudness
    if measured is None or measured.integrated_lufs is None:
        return None
    low, high = bounds
    if low <= measured.integrated_lufs <= high:
        return None
    return f"integrated loudness is {measured.integrated_lufs:.1f} LUFS, expected {low:g} to {high:g}"


@rule("max_true_peak_db")
def max_true_peak_db(info: MediaInfo, limit: float) -> str | None:
    measured = info.loudness
    if measured is None or measured.true_peak_db is None or measured.true_peak_db <= limit:
        return None
    return f"true peak is {measured.true_peak_db:.1f} dBTP, maximum is {limit:g}"


def lint(info: MediaInfo, require: dict[str, Any], recommend: dict[str, Any]) -> list[Finding]:
    findings = []
    for severity, table in (("error", require), ("warning", recommend)):
        for key, value in table.items():
            message = RULES[key](info, value)
            if message:
                findings.append(Finding(key, severity, message))
    return findings
