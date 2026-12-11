import pytest

from tests.conftest import good_reel
from vidlint.probe import Loudness
from vidlint.profile import ProfileError, bundled_names, load_profile, parse_profile
from vidlint.rules import RULES, lint, ratio


def keys(info, profile_name):
    profile = load_profile(profile_name)
    return {(f.key, f.severity) for f in lint(info, profile.require, profile.recommend)}


@pytest.mark.parametrize("name", ["reels", "shorts", "telegram-bot", "youtube"])
def test_a_well_formed_vertical_clip_passes_every_bundled_profile(name):
    assert keys(good_reel(), name) == set()


@pytest.mark.parametrize(
    ("change", "broken_key"),
    [
        ({"containers": frozenset({"matroska", "webm"})}, "containers"),
        ({"faststart": False}, "faststart"),
        ({"v_codec": "vp9"}, "video_codecs"),
        ({"v_interlaced": True}, "progressive"),
        ({"v_pixel_format": "yuv444p"}, "chroma"),
        ({"v_fps": 120.0}, "fps"),
        ({"v_fps": 15.0}, "fps"),
        ({"v_width": 2160, "v_height": 3840}, "max_width"),
        ({"v_bitrate_kbps": 40000.0}, "max_video_bitrate_kbps"),
        ({"a_codec": "opus"}, "audio_codecs"),
        ({"a_sample_rate": 96000}, "max_audio_sample_rate"),
        ({"a_channels": 6}, "max_audio_channels"),
        ({"duration_s": 2.0}, "duration"),
        ({"duration_s": 901.0}, "duration"),
        ({"size_bytes": 301 * 1024 * 1024}, "max_size_mb"),
    ],
)
def test_each_reels_requirement_is_enforced_on_its_own(change, broken_key):
    assert keys(good_reel(**change), "reels") == {(broken_key, "error")}


def test_measurement_noise_does_not_trip_the_limits():
    info = good_reel(v_fps=29.97, duration_s=900.03)
    assert keys(info, "reels") == set()
    assert keys(good_reel(v_fps=23.976), "reels") == set()


def test_ten_bit_420_counts_as_420():
    assert keys(good_reel(v_codec="hevc", v_pixel_format="yuv420p10le"), "reels") == set()


def test_a_landscape_clip_is_allowed_on_reels_but_flagged_as_not_recommended():
    info = good_reel(v_width=1920, v_height=1080)
    assert keys(info, "reels") == {("aspect", "warning")}


def test_shorts_rejects_only_length_and_advises_on_the_rest():
    info = good_reel(duration_s=200.0, v_width=1920, v_height=1080, a_sample_rate=44100)
    assert keys(info, "shorts") == {("duration", "error"), ("aspect", "warning"), ("audio_sample_rate", "warning")}


def test_telegram_bot_limit_is_fifty_megabytes():
    assert keys(good_reel(size_bytes=50 * 1024 * 1024), "telegram-bot") == set()
    assert keys(good_reel(size_bytes=50 * 1024 * 1024 + 1), "telegram-bot") == {("max_size_mb", "error")}


def test_audio_rules_do_not_fire_on_a_silent_file_unless_audio_is_required():
    silent = good_reel(audio=None)
    assert keys(silent, "reels") == set()
    assert [f.key for f in lint(silent, {"has_audio": True}, {})] == ["has_audio"]


def test_loudness_rules_pass_until_measured_then_use_the_measurement():
    spec = {"loudness_lufs": [-16, -12], "max_true_peak_db": -1}
    assert lint(good_reel(), spec, {}) == []
    quiet = good_reel(loudness=Loudness(integrated_lufs=-27.3, true_peak_db=-0.2))
    messages = [f.message for f in lint(quiet, spec, {})]
    assert messages == ["integrated loudness is -27.3 LUFS, expected -16 to -12", "true peak is -0.2 dBTP, maximum is -1"]


def test_messages_say_what_was_found_and_what_was_expected():
    profile = load_profile("reels")
    (finding,) = lint(good_reel(v_width=1920, v_height=1080), profile.require, profile.recommend)
    assert finding.message == "aspect ratio is 16:9 (1920x1080), expected 9:16"
    shorts = load_profile("shorts")
    (finding,) = lint(good_reel(v_width=1920, v_height=1080), shorts.require, shorts.recommend)
    assert finding.message == "aspect ratio is 16:9 (1920x1080), expected 1:1 or taller"


def test_ratio_accepts_numbers_and_ratio_strings():
    assert ratio("9:16") == ratio("9/16") == ratio(0.5625) == 0.5625


def test_every_bundled_profile_cites_its_source_and_uses_only_known_keys():
    for name in bundled_names():
        profile = load_profile(name)
        assert profile.source.startswith("https://") and profile.verified, name
        assert set(profile.require) | set(profile.recommend) <= set(RULES), name


def test_a_misspelt_key_is_an_error_not_a_check_that_never_runs():
    with pytest.raises(ProfileError, match=r"unknown key\(s\) in \[require\]: max_widht"):
        parse_profile("[require]\nmax_widht = 1920\n", "house")


def test_custom_profiles_load_from_a_path_and_unknown_names_list_the_choices(tmp_path):
    path = tmp_path / "house.toml"
    path.write_text('title = "House style"\n[require]\nmax_size_mb = 8\n')
    profile = load_profile(str(path))
    assert (profile.name, profile.title, profile.require) == ("house", "House style", {"max_size_mb": 8})
    with pytest.raises(ProfileError, match="available: reels, shorts, telegram-bot, youtube"):
        load_profile("tiktok")
