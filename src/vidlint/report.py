"""Formatting results for people, scripts and CI."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from vidlint.probe import MediaInfo
from vidlint.profile import Profile
from vidlint.rules import Finding


@dataclass(frozen=True)
class Result:
    info: MediaInfo
    profile: Profile
    findings: list[Finding]

    @property
    def errors(self) -> int:
        return sum(f.severity == "error" for f in self.findings)

    @property
    def warnings(self) -> int:
        return sum(f.severity == "warning" for f in self.findings)


def describe(info: MediaInfo) -> str:
    parts = []
    if info.video:
        v = info.video
        parts.append(f"{v.codec} {v.width}x{v.height} {v.fps:.4g} fps")
    if info.audio:
        a = info.audio
        parts.append(f"{a.codec} {a.sample_rate} Hz {a.channels} ch")
    parts.append(f"{info.duration_s:.1f} s")
    parts.append(f"{info.size_mb:.1f} MB")
    return " · ".join(parts)


def as_text(results: list[Result]) -> str:
    lines: list[str] = []
    last_path = None
    for result in results:
        if result.info.path != last_path:
            if lines:
                lines.append("")
            lines.append(f"{result.info.path}")
            lines.append(f"  {describe(result.info)}")
            last_path = result.info.path
        if not result.findings:
            lines.append(f"  ✓ {result.profile.title}")
            continue
        verdict = "✗" if result.errors else "!"
        lines.append(f"  {verdict} {result.profile.title}")
        for finding in result.findings:
            lines.append(f"      {finding.severity:<7} {finding.key:<22} {finding.message}")
    errors = sum(r.errors for r in results)
    warnings = sum(r.warnings for r in results)
    lines.append("")
    lines.append(f"{errors} error(s), {warnings} warning(s)")
    return "\n".join(lines)


def as_dict(result: Result) -> dict[str, Any]:
    info = result.info
    return {
        "file": str(info.path),
        "profile": result.profile.name,
        "passed": result.errors == 0,
        "errors": result.errors,
        "warnings": result.warnings,
        "findings": [{"key": f.key, "severity": f.severity, "message": f.message} for f in result.findings],
        "media": {
            "duration_s": round(info.duration_s, 3),
            "size_mb": round(info.size_mb, 3),
            "video": vars(info.video) if info.video else None,
            "audio": vars(info.audio) if info.audio else None,
            "faststart": info.faststart,
            "loudness": vars(info.loudness) if info.loudness else None,
        },
    }


def as_json(results: list[Result]) -> str:
    return json.dumps([as_dict(r) for r in results], indent=2)


def as_github(results: list[Result]) -> str:
    """GitHub Actions workflow commands, so findings show up as annotations on the run."""
    lines = []
    for result in results:
        for finding in result.findings:
            title = f"{result.profile.title}: {finding.key}"
            lines.append(f"::{finding.severity} file={result.info.path},title={title}::{finding.message}")
    return "\n".join(lines)
