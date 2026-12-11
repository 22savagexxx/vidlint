import struct
from pathlib import Path

from vidlint.deep import parse_ebur128
from vidlint.probe import moov_before_mdat, parse_probe


def box(kind: bytes, payload: bytes = b"") -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def probe_json(**video):
    stream = {"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080,
              "avg_frame_rate": "30000/1001", "pix_fmt": "yuv420p", "bit_rate": "5000000", **video}
    return {
        "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "12.5"},
        "streams": [
            {"codec_type": "video", "codec_name": "mjpeg", "width": 600, "height": 600, "disposition": {"attached_pic": 1}},
            stream,
            {"codec_type": "audio", "codec_name": "aac", "sample_rate": "44100", "channels": 2, "bit_rate": "128000"},
        ],
    }


def test_parse_reads_the_real_video_stream_not_the_cover_image():
    info = parse_probe(probe_json(), Path("a.mp4"), 1024 * 1024, True)

    assert (info.video.codec, info.video.width, info.video.height) == ("h264", 1920, 1080)
    assert round(info.video.fps, 3) == 29.97
    assert info.video.bitrate_kbps == 5000.0
    assert (info.audio.codec, info.audio.sample_rate, info.audio.channels) == ("aac", 44100, 2)
    assert info.containers >= {"mp4", "mov"} and info.duration_s == 12.5 and info.size_mb == 1.0


def test_rotation_metadata_swaps_width_and_height():
    """Phones record portrait video as landscape pixels plus a rotation flag."""
    rotated = parse_probe(probe_json(side_data_list=[{"rotation": -90}]), Path("a.mp4"), 1, True)
    legacy = parse_probe(probe_json(tags={"rotate": "90"}), Path("a.mp4"), 1, True)
    upside_down = parse_probe(probe_json(side_data_list=[{"rotation": 180}]), Path("a.mp4"), 1, True)

    assert (rotated.video.width, rotated.video.height) == (1080, 1920)
    assert (legacy.video.width, legacy.video.height) == (1080, 1920)
    assert (upside_down.video.width, upside_down.video.height) == (1920, 1080)
    assert round(rotated.aspect, 4) == 0.5625


def test_interlaced_and_missing_fields_are_handled():
    info = parse_probe(probe_json(field_order="tt", bit_rate="N/A", avg_frame_rate="0/0", r_frame_rate="25/1"), Path("a.mp4"), 1, None)
    assert info.video.interlaced is True
    assert info.video.bitrate_kbps is None
    assert info.video.fps == 25.0


def test_moov_position_is_read_from_the_box_layout(tmp_path):
    fast, slow, wide, junk = (tmp_path / n for n in ("fast.mp4", "slow.mp4", "wide.mp4", "junk.bin"))
    fast.write_bytes(box(b"ftyp", b"isom") + box(b"moov", b"x" * 20) + box(b"mdat", b"y" * 50))
    slow.write_bytes(box(b"ftyp", b"isom") + box(b"free") + box(b"mdat", b"y" * 50) + box(b"moov", b"x" * 20))
    # A 64-bit box size (length field == 1) ahead of moov must be skipped correctly.
    wide.write_bytes(box(b"ftyp", b"isom") + struct.pack(">I4sQ", 1, b"free", 16 + 8) + b"z" * 8 + box(b"moov"))
    junk.write_bytes(b"\x00\x01\x02 this is not a media file at all")

    assert moov_before_mdat(fast) is True
    assert moov_before_mdat(slow) is False
    assert moov_before_mdat(wide) is True
    assert moov_before_mdat(junk) is None


def test_loudness_is_read_from_the_summary_not_from_per_frame_lines():
    stderr = """\
[Parsed_ebur128_0 @ 0x1] t: 0.5 TARGET:-23 LUFS M: -40.0 S:-120.7 I: -70.0 LUFS LRA: 0.0 LU
[Parsed_ebur128_0 @ 0x1] Summary:

  Integrated loudness:
    I:         -16.4 LUFS
    Threshold: -26.4 LUFS

  Loudness range:
    LRA:         3.1 LU

  True peak:
    Peak:       -1.2 dBFS
"""
    loudness = parse_ebur128(stderr)
    assert (loudness.integrated_lufs, loudness.true_peak_db) == (-16.4, -1.2)
    assert parse_ebur128("no summary here").integrated_lufs is None
