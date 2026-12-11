"""End to end, with the real ffmpeg and ffprobe."""

import json

import pytest

from vidlint.cli import main
from vidlint.probe import probe

pytestmark = pytest.mark.ffmpeg


def test_check_reports_findings_and_exits_non_zero(clips, capsys):
    code = main(["check", str(clips["webm"]), "-p", "reels", "--format", "json"])
    (report,) = json.loads(capsys.readouterr().out)

    assert code == 1 and report["passed"] is False
    assert {f["key"] for f in report["findings"]} == {"containers", "video_codecs", "max_width", "audio_codecs"}
    assert report["media"]["video"]["width"] == 2160


def test_warnings_fail_only_in_strict_mode(clips, capsys):
    assert main(["check", str(clips["ready"]), "-p", "reels"]) == 0
    assert main(["check", str(clips["ready"]), "-p", "reels", "--strict"]) == 1
    assert "expected 9:16" in capsys.readouterr().out


def test_github_format_emits_workflow_annotations(clips, capsys):
    main(["check", str(clips["plain"]), "-p", "reels", "--format", "github"])
    line = capsys.readouterr().out.strip()
    assert line.startswith(f"::error file={clips['plain']},title=Instagram Reels: faststart::")


def test_fix_remuxes_a_file_that_only_lacks_faststart(clips, tmp_path, capsys):
    out = tmp_path / "fixed.mp4"
    assert main(["fix", str(clips["plain"]), "-p", "reels", "-o", str(out)]) == 0

    fixed, original = probe(out), probe(clips["plain"])
    assert fixed.faststart is True and original.faststart is False
    assert fixed.video.bitrate_kbps == original.video.bitrate_kbps   # streams were copied
    assert main(["check", str(out), "-p", "reels"]) == 0


def test_fix_transcodes_a_webm_into_a_file_that_passes(clips, tmp_path):
    out = tmp_path / "reel.mp4"
    assert main(["fix", str(clips["webm"]), "-p", "reels", "-o", str(out)]) == 0

    fixed = probe(out)
    assert (fixed.video.codec, fixed.audio.codec, fixed.video.width) == ("h264", "aac", 1920)
    assert main(["check", str(out), "-p", "reels"]) == 0


def test_fix_fits_a_file_under_a_size_limit_shrinking_the_frame_if_it_must(clips, tmp_path, capsys):
    house = tmp_path / "house.toml"
    house.write_text("[require]\nmax_size_mb = 0.5\n")
    out = tmp_path / "small.mp4"
    assert probe(clips["heavy"]).size_mb > 3

    assert main(["fix", str(clips["heavy"]), "-p", str(house), "-o", str(out)]) == 0

    fixed = probe(out)
    assert 0.25 < fixed.size_mb <= 0.5
    assert fixed.video.width < 1280 and fixed.video.width / fixed.video.height == pytest.approx(16 / 9, rel=0.01)
    assert "so the bitrate is enough for the picture" in capsys.readouterr().out
    assert not list(tmp_path.glob("*.vidlint-pass*"))   # two-pass logs are cleaned up


def test_dry_run_prints_commands_and_writes_nothing(clips, tmp_path, capsys):
    out = tmp_path / "never.mp4"
    assert main(["fix", str(clips["plain"]), "-p", "reels", "-o", str(out), "--dry-run"]) == 0
    assert "ffmpeg -hide_banner" in capsys.readouterr().out and not out.exists()


def test_fix_never_overwrites_its_input(clips, capsys):
    assert main(["fix", str(clips["plain"]), "-p", "reels", "-o", str(clips["plain"])]) == 2
    assert "refusing to overwrite" in capsys.readouterr().err


def test_deep_check_measures_loudness(clips, tmp_path, capsys):
    house = tmp_path / "loud.toml"
    house.write_text("[require]\nloudness_lufs = [-5, 0]\n")
    assert main(["check", str(clips["plain"]), "-p", str(house)]) == 1
    assert "integrated loudness is -" in capsys.readouterr().out


def test_unreadable_input_and_unknown_profile_exit_with_a_usage_error(tmp_path, capsys):
    bogus = tmp_path / "notes.mp4"
    bogus.write_text("not a video")
    assert main(["check", str(bogus), "-p", "reels"]) == 2
    assert main(["check", str(tmp_path / "missing.mp4"), "-p", "reels"]) == 2
    assert main(["check", str(bogus), "-p", "tiktok"]) == 2
    assert "unknown profile 'tiktok'" in capsys.readouterr().err
