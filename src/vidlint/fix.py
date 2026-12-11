"""Working out how to make a file pass a profile, with the least re-encoding.

`plan_fix` is pure: it looks at the findings and returns the ffmpeg commands
to run, or the reasons it cannot fix the file. Nothing is changed unless a
finding calls for it, so a file that only lacks faststart is remuxed in a
second, not re-encoded.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from vidlint.probe import MediaInfo
from vidlint.profile import Profile
from vidlint.rules import Finding, lint, ratio

VIDEO_ENCODERS = {"h264": "libx264", "hevc": "libx265"}
AUDIO_ENCODERS = {"aac": "aac", "opus": "libopus"}
CONTAINER_SUFFIX = {"mp4": ".mp4", "mov": ".mov", "matroska": ".mkv", "webm": ".webm"}
AUDIO_KBPS = 128
# Share of the size limit to aim for, leaving room for container overhead and rate-control drift.
SIZE_SAFETY = 0.95
MIN_VIDEO_KBPS = 150
# Below this many bits per pixel per frame, H.264 turns to blocks; shrink the frame instead.
MIN_BITS_PER_PIXEL = 0.05
MIN_SHORT_SIDE = 240
REFRAME_MODES = ("pad", "crop")

# Findings that are cured by rewriting the container without touching the streams.
REMUX_KEYS = {"containers", "faststart"}
VIDEO_KEYS = {
    "video_codecs", "progressive", "chroma", "fps", "max_width", "max_height",
    "max_short_side", "aspect", "max_video_bitrate_kbps",
}
AUDIO_KEYS = {"audio_codecs", "max_audio_sample_rate", "audio_sample_rate", "max_audio_channels", "loudness_lufs", "max_true_peak_db"}


@dataclass(frozen=True)
class FixOptions:
    strict: bool = False          # also fix warnings, not only errors
    reframe: str | None = None    # "pad" or "crop": allow changing the aspect ratio
    trim: bool = False            # allow cutting the end off a file that is too long


@dataclass
class FixPlan:
    commands: list[list[str]] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)       # what will be done, in words
    unfixable: list[str] = field(default_factory=list)     # what will not, and why
    output_suffix: str = ".mp4"

    @property
    def needed(self) -> bool:
        return bool(self.commands)


def _even(value: float) -> int:
    return max(2, int(value) // 2 * 2)


def _target_size(
    info: MediaInfo, spec: dict[str, Any], reframe: str | None, actions: list[str], budget_kbps: float | None = None
) -> tuple[int, int, list[str]]:
    """The output frame size and the filters that produce it.

    With a bitrate budget, the frame is also shrunk until each pixel gets
    enough bits: a sharp small picture beats a full-size one made of blocks.
    """
    video = info.video
    width, height = video.width, video.height
    filters: list[str] = []

    if "aspect" in spec and reframe:
        low, high = ratio(spec["aspect"][0]), ratio(spec["aspect"][1])
        current = width / height
        wanted = min(max(current, low), high)
        if abs(wanted - current) > 0.01:
            if reframe == "crop":
                new_w, new_h = (_even(height * wanted), height) if current > wanted else (width, _even(width / wanted))
                filters.append(f"crop={new_w}:{new_h}")
                actions.append(f"crop to {new_w}x{new_h}")
            else:
                new_w, new_h = (width, _even(width / wanted)) if current > wanted else (_even(height * wanted), height)
                filters.append(f"pad={new_w}:{new_h}:(ow-iw)/2:(oh-ih)/2:black")
                actions.append(f"pad to {new_w}x{new_h} with black bars")
            width, height = new_w, new_h

    scale = 1.0
    if "max_width" in spec:
        scale = min(scale, spec["max_width"] / width)
    if "max_height" in spec:
        scale = min(scale, spec["max_height"] / height)
    if "max_short_side" in spec:
        scale = min(scale, spec["max_short_side"] / min(width, height))
    starved = False
    if budget_kbps and budget_kbps >= MIN_VIDEO_KBPS and video.fps:   # a smaller budget is refused by the caller
        affordable_pixels = budget_kbps * 1000 / (video.fps * MIN_BITS_PER_PIXEL)
        fit = (affordable_pixels / (width * height)) ** 0.5
        floor = MIN_SHORT_SIDE / min(width, height)
        if fit < scale:
            scale, starved = max(fit, min(floor, scale)), True
    if scale < 1.0:
        width, height = _even(width * scale), _even(height * scale)
        filters.append(f"scale={width}:{height}")
        actions.append(f"scale down to {width}x{height}" + (" so the bitrate is enough for the picture" if starved else ""))
    return width, height, filters


def plan_fix(info: MediaInfo, profile: Profile, output: Path, options: FixOptions | None = None) -> FixPlan:
    options = options or FixOptions()
    spec = effective_spec(profile, options.strict)
    findings = lint(info, spec, {})
    plan = FixPlan(output_suffix=_suffix(info, spec))
    if not findings:
        return plan
    keys = {f.key for f in findings}

    if "duration" in keys:
        low, high = spec["duration"]
        if info.duration_s < low:
            plan.unfixable.append(f"too short ({info.duration_s:.1f} s, minimum {low:g}): vidlint does not invent footage")
        elif not options.trim:
            plan.unfixable.append(f"too long ({info.duration_s:.1f} s, maximum {high:g}): pass --trim to cut the end off")
    if "aspect" in keys and not options.reframe:
        plan.unfixable.append("aspect ratio is out of range: pass --reframe pad or --reframe crop to change the frame")
    if "has_audio" in keys:
        plan.unfixable.append("no audio track: vidlint does not add one")

    out_duration = info.duration_s
    trim_args: list[str] = []
    if "duration" in keys and options.trim and info.duration_s > spec["duration"][1]:
        out_duration = float(spec["duration"][1])
        trim_args = ["-t", f"{out_duration:g}"]
        plan.actions.append(f"trim to {out_duration:g} s")

    encode_video = bool(keys & VIDEO_KEYS) and info.video is not None
    encode_audio = bool(keys & AUDIO_KEYS) and info.audio is not None
    size_limited = "max_size_mb" in keys
    if size_limited or trim_args:
        encode_video = info.video is not None   # the only way to hit a size, and a clean cut needs a re-encode

    video_args: list[str] = ["-c:v", "copy"] if info.video else ["-vn"]
    passes = 1
    if encode_video:
        codec = _pick(info.video.codec, spec.get("video_codecs"), VIDEO_ENCODERS)
        if codec is None:
            plan.unfixable.append(f"no encoder for the required video codec ({', '.join(spec['video_codecs'])})")
            return _finish(plan)
        budget = _video_budget_kbps(spec, out_duration, has_audio=info.audio is not None) if size_limited else None
        _width, _height, filters = _target_size(info, spec, options.reframe, plan.actions, budget)
        if info.video.interlaced and spec.get("progressive"):
            filters.insert(0, "yadif")
            plan.actions.append("deinterlace")
        if "fps" in keys:
            target_fps = min(max(info.video.fps, spec["fps"][0]), spec["fps"][1])
            filters.append(f"fps={target_fps:g}")
            plan.actions.append(f"change frame rate to {target_fps:g} fps")
        video_args = ["-c:v", VIDEO_ENCODERS[codec], "-preset", "medium", "-pix_fmt", "yuv420p"]
        if filters:
            video_args += ["-vf", ",".join(filters)]
        if codec != info.video.codec:
            plan.actions.append(f"re-encode video as {codec}")

        if budget is not None:
            if budget < MIN_VIDEO_KBPS:
                plan.unfixable.append(
                    f"fitting {out_duration:.0f} s into {spec['max_size_mb']:g} MB leaves {budget:.0f} kbps for video, "
                    "which is not watchable: shorten the video first"
                )
                return _finish(plan)
            video_args += ["-b:v", f"{budget:.0f}k"]
            passes = 2
            plan.actions.append(f"two-pass encode at {budget:.0f} kbps to fit {spec['max_size_mb']:g} MB")
        else:
            video_args += ["-crf", "20"]
            ceiling = spec.get("max_video_bitrate_kbps")
            if ceiling:
                video_args += ["-maxrate", f"{ceiling:g}k", "-bufsize", f"{ceiling * 2:g}k"]
            if not plan.actions or all("trim" in a for a in plan.actions):
                plan.actions.append("re-encode video")

    audio_args: list[str] = ["-c:a", "copy"] if info.audio else ["-an"]
    if info.audio and (encode_audio or (encode_video and size_limited)):
        codec = _pick(info.audio.codec, spec.get("audio_codecs"), AUDIO_ENCODERS)
        if codec is None:
            plan.unfixable.append(f"no encoder for the required audio codec ({', '.join(spec['audio_codecs'])})")
            return _finish(plan)
        rate = spec.get("audio_sample_rate") or min(info.audio.sample_rate, spec.get("max_audio_sample_rate", 48000))
        channels = min(info.audio.channels, spec.get("max_audio_channels", info.audio.channels))
        audio_args = ["-c:a", AUDIO_ENCODERS[codec], "-b:a", f"{AUDIO_KBPS}k", "-ar", str(rate), "-ac", str(channels)]
        if "loudness_lufs" in spec and keys & {"loudness_lufs", "max_true_peak_db"}:
            target = sum(spec["loudness_lufs"]) / 2
            peak = min(spec.get("max_true_peak_db", -1.5), -1.0)
            audio_args += ["-af", f"loudnorm=I={target:g}:TP={peak:g}:LRA=11"]
            plan.actions.append(f"normalise loudness to {target:g} LUFS")
        plan.actions.append(f"re-encode audio as {codec}, {rate} Hz, {channels} ch")

    if plan.unfixable and not (encode_video or encode_audio or keys & REMUX_KEYS):
        return _finish(plan)

    container_args = ["-movflags", "+faststart"] if plan.output_suffix in (".mp4", ".mov") else []
    if keys & REMUX_KEYS and not (encode_video or encode_audio):
        plan.actions.append("rewrite the container without re-encoding")
    base = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(info.path), *trim_args]
    if passes == 2:
        log = str(output.with_suffix(".vidlint-pass"))
        plan.commands.append([*base, *video_args, "-pass", "1", "-passlogfile", log, "-an", "-f", "null", "-"])
        plan.commands.append([*base, *video_args, "-pass", "2", "-passlogfile", log, *audio_args, *container_args, str(output)])
    else:
        plan.commands.append([*base, *video_args, *audio_args, *container_args, str(output)])
    return plan


def _finish(plan: FixPlan) -> FixPlan:
    plan.commands.clear()
    plan.actions.clear()
    return plan


def _suffix(info: MediaInfo, spec: dict[str, Any]) -> str:
    allowed = spec.get("containers")
    if not allowed:
        return info.path.suffix or ".mp4"
    if info.path.suffix.lstrip(".").lower() in allowed and info.containers & set(allowed):
        return info.path.suffix
    return CONTAINER_SUFFIX.get(allowed[0], ".mp4")


def _pick(current: str, allowed: list[str] | None, encoders: dict[str, str]) -> str | None:
    """Keep the current codec if it is allowed and we can encode it, else the first allowed one we can."""
    if allowed is None:
        return current if current in encoders else next(iter(encoders))
    if current in allowed and current in encoders:
        return current
    return next((codec for codec in allowed if codec in encoders), None)


def _video_budget_kbps(spec: dict[str, Any], duration_s: float, has_audio: bool) -> float | None:
    limit = spec.get("max_size_mb")
    if not limit or duration_s <= 0:
        return None
    total = limit * 8 * 1024 * SIZE_SAFETY / duration_s
    budget = total - (AUDIO_KBPS if has_audio else 0)
    ceiling = spec.get("max_video_bitrate_kbps")
    return min(budget, ceiling) if ceiling else budget


class FixError(RuntimeError):
    pass


def run_plan(plan: FixPlan, output: Path) -> None:
    """Execute a plan. Leaves no partial output behind on failure."""
    try:
        for command in plan.commands:
            completed = subprocess.run(command, capture_output=True, text=True, check=False)
            if completed.returncode != 0:
                detail = completed.stderr.strip().splitlines()[-1:] or ["ffmpeg failed"]
                raise FixError(detail[0])
    except FileNotFoundError:
        raise FixError("ffmpeg was not found on PATH; install FFmpeg") from None
    except FixError:
        output.unlink(missing_ok=True)
        raise
    finally:
        for leftover in output.parent.glob(f"{output.stem}.vidlint-pass*"):
            leftover.unlink(missing_ok=True)


def effective_spec(profile: Profile, strict: bool) -> dict[str, Any]:
    """What a fix aims for. In strict mode a recommendation replaces the looser requirement for the same key."""
    return {**profile.require, **(profile.recommend if strict else {})}


def remaining_findings(info: MediaInfo, profile: Profile, strict: bool) -> list[Finding]:
    return lint(info, effective_spec(profile, strict), {})
