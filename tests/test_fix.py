from pathlib import Path

from tests.conftest import good_reel
from vidlint.fix import FixOptions, plan_fix
from vidlint.profile import load_profile, parse_profile

OUT = Path("out.mp4")


def plan(info, profile="reels", **options):
    return plan_fix(info, load_profile(profile), OUT, FixOptions(**options))


def test_a_passing_file_needs_nothing():
    result = plan(good_reel())
    assert not result.needed and result.unfixable == []


def test_a_missing_faststart_is_fixed_by_remuxing_not_re_encoding():
    (command,) = plan(good_reel(faststart=False)).commands
    assert command[command.index("-c:v") + 1] == "copy"
    assert command[command.index("-c:a") + 1] == "copy"
    assert command[-3:] == ["-movflags", "+faststart", "out.mp4"]


def test_a_wrong_audio_codec_leaves_the_video_untouched():
    result = plan(good_reel(a_codec="opus"))
    (command,) = result.commands
    assert command[command.index("-c:v") + 1] == "copy"
    assert command[command.index("-c:a") + 1] == "aac"
    assert result.actions == ["re-encode audio as aac, 48000 Hz, 2 ch"]


def test_an_oversized_frame_is_scaled_to_the_limit_keeping_its_shape_and_even_dimensions():
    result = plan(good_reel(v_width=2160, v_height=3840, v_codec="vp9"))
    (command,) = result.commands
    assert "scale=1920:3412" in command[command.index("-vf") + 1]
    assert command[command.index("-c:v") + 1] == "libx264"
    assert command[command.index("-maxrate") + 1] == "25000k"


def test_an_allowed_codec_is_kept_when_only_the_frame_rate_is_wrong():
    result = plan(good_reel(v_codec="hevc", v_fps=120.0))
    (command,) = result.commands
    assert command[command.index("-c:v") + 1] == "libx265"
    assert "fps=60" in command[command.index("-vf") + 1]


def test_fitting_a_size_limit_uses_two_passes_at_a_computed_bitrate():
    info = good_reel(size_bytes=400 * 1024 * 1024, duration_s=60.0)
    result = plan(info, "telegram-bot")
    first, second = result.commands
    # 50 MB * 95% over 60 s is 6485 kbps in total, minus 128 for audio.
    assert first[first.index("-b:v") + 1] == second[second.index("-b:v") + 1] == "6357k"
    assert first[-3:] == ["-f", "null", "-"] and "-an" in first
    assert second[-1] == "out.mp4" and second[second.index("-pass") + 1] == "2"


def test_a_tight_size_limit_shrinks_the_frame_rather_than_starving_it():
    info = good_reel(size_bytes=400 * 1024 * 1024, duration_s=300.0)   # leaves about 1.2 Mbps for 1080x1920
    result = plan(info, "telegram-bot")
    scale = next(f for f in result.commands[0][result.commands[0].index("-vf") + 1].split(",") if f.startswith("scale="))
    width, height = map(int, scale.removeprefix("scale=").split(":"))
    assert width < 1080 and width % 2 == 0 and height % 2 == 0
    assert abs(width / height - 9 / 16) < 0.01
    assert min(width, height) >= 240


def test_a_file_too_long_for_its_size_limit_is_refused_instead_of_being_ruined():
    info = good_reel(size_bytes=3000 * 1024 * 1024, duration_s=3 * 3600.0)
    result = plan(info, "telegram-bot")
    assert not result.needed
    assert "is not watchable: shorten the video first" in result.unfixable[0]


def test_changes_to_the_picture_or_length_need_explicit_permission():
    too_long = good_reel(duration_s=1200.0)
    assert "pass --trim" in plan(too_long).unfixable[0] and not plan(too_long).needed
    trimmed = plan(too_long, trim=True)
    assert trimmed.unfixable == [] and "-t" in trimmed.commands[0] and "trim to 900 s" in trimmed.actions

    landscape = good_reel(v_width=1920, v_height=1080)
    assert not plan(landscape).needed                      # only a warning: nothing to do by default
    assert "pass --reframe" in plan(landscape, strict=True).unfixable[0]


def test_reframing_pads_or_crops_to_the_recommended_shape():
    landscape = good_reel(v_width=1920, v_height=1080)
    padded = plan(landscape, strict=True, reframe="pad").commands[0]
    cropped = plan(landscape, strict=True, reframe="crop").commands[0]
    assert "pad=1920:3412:(ow-iw)/2:(oh-ih)/2:black" in padded[padded.index("-vf") + 1]
    assert cropped[cropped.index("-vf") + 1] == "crop=606:1080"


def test_things_that_cannot_be_fixed_are_reported_with_the_reason():
    assert "vidlint does not invent footage" in plan(good_reel(duration_s=1.0)).unfixable[0]
    av1_only = parse_profile('[require]\nvideo_codecs = ["av1"]\n', "house")
    result = plan_fix(good_reel(), av1_only, OUT)
    assert result.unfixable == ["no encoder for the required video codec (av1)"] and not result.needed


def test_loudness_out_of_range_is_normalised_to_the_middle_of_the_target():
    from vidlint.probe import Loudness

    house = parse_profile("[require]\nloudness_lufs = [-16, -12]\nmax_true_peak_db = -1\n", "house")
    quiet = good_reel(loudness=Loudness(-27.0, -9.0))
    (command,) = plan_fix(quiet, house, OUT).commands
    assert command[command.index("-af") + 1] == "loudnorm=I=-14:TP=-1:LRA=11"
    assert command[command.index("-c:v") + 1] == "copy"


def test_output_keeps_the_extension_when_allowed_and_switches_when_not():
    assert plan(good_reel(path=Path("a.mov"), faststart=False)).output_suffix == ".mov"
    assert plan(good_reel(path=Path("a.webm"), containers=frozenset({"matroska", "webm"}))).output_suffix == ".mp4"
