"""Checks that need to decode the file, not just read its headers."""

from __future__ import annotations

import re
import subprocess
from dataclasses import replace

from vidlint.probe import Loudness, MediaInfo, ProbeError

_INTEGRATED = re.compile(r"\bI:\s+(-?\d+(?:\.\d+)?) LUFS")
_PEAK = re.compile(r"\bPeak:\s+(-?\d+(?:\.\d+)?) dBFS")


def parse_ebur128(stderr: str) -> Loudness:
    """Read the summary block that ffmpeg's ebur128 filter prints at the end of a run."""
    summary = stderr[stderr.rfind("Summary:") :] if "Summary:" in stderr else ""
    integrated = _INTEGRATED.search(summary)
    peak = _PEAK.search(summary)
    return Loudness(
        integrated_lufs=float(integrated.group(1)) if integrated else None,
        true_peak_db=float(peak.group(1)) if peak else None,
    )


def measure(info: MediaInfo) -> MediaInfo:
    """Return `info` with loudness measured. Files without audio are returned unchanged."""
    if info.audio is None:
        return info
    command = ["ffmpeg", "-hide_banner", "-nostats", "-i", str(info.path), "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=600, check=False)
    except FileNotFoundError:
        raise ProbeError("ffmpeg was not found on PATH; install FFmpeg") from None
    except subprocess.TimeoutExpired:
        raise ProbeError(f"{info.path}: loudness measurement timed out") from None
    if completed.returncode != 0:
        raise ProbeError(f"{info.path}: loudness measurement failed")
    return replace(info, loudness=parse_ebur128(completed.stderr))
