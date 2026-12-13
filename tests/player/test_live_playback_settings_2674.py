"""#2674: live tv playback settings drive the relay, and the relay reports
what it is doing."""

from __future__ import annotations

import os

import pytest

from core.player.live import playback_settings as ps
from core.player.live import relay

IPTV = {"id": "c1", "source_id": "m3u", "display_name": "BBC America", "stream_url": "http://u:p@x/1.ts",
        "source_kind": "m3u"}
OTA = {"id": "c2", "source_id": "hd", "display_name": "NBC", "stream_url": "http://192.168.1.50/auto/v5.1",
       "source_kind": "hdhomerun"}


class _Proc:
    def poll(self):
        return None

    def terminate(self):
        pass

    def wait(self, timeout=None):
        return 0


def test_settings_are_kept_in_bounds():
    conf = ps.normalize({"video": "weird", "segment_seconds": 99, "timeshift_minutes": -5, "reconnect": 0,
                         "max_streams": "3", "junk": 1})
    assert conf["video"] == "auto" and conf["segment_seconds"] == 10 and conf["timeshift_minutes"] == 0
    assert conf["reconnect"] is False and conf["max_streams"] == 3 and "junk" not in conf


def test_defaults_keep_the_old_behaviour():
    copy = relay.relay_plan(IPTV, {})
    assert copy["transcode"] is False and copy["segment"] == 3
    assert copy["list_size"] == relay.TIMESHIFT_LIST_SIZE
    ota = relay.relay_plan(OTA, {"encoder": "cpu"})
    assert ota["transcode"] is True and ota["deinterlace"] is True and ota["encoder"].key == "cpu"


def test_transcode_and_copy_build_their_commands(tmp_path):
    cmd = relay._default_ffmpeg_cmd(IPTV, str(tmp_path), relay.relay_plan(IPTV, {"video": "transcode",
                                                                               "encoder": "cpu"}))
    assert cmd[cmd.index("-c:v") + 1] == "libx264" and "yadif=0:-1:0" not in cmd
    cmd = relay._default_ffmpeg_cmd(OTA, str(tmp_path), relay.relay_plan(OTA, {"video": "copy"}))
    assert cmd[cmd.index("-c:v") + 1] == "copy"
    cmd = relay._default_ffmpeg_cmd(IPTV, str(tmp_path), relay.relay_plan(
        IPTV, {"segment_seconds": 6, "timeshift_minutes": 60, "reconnect": False}))
    assert cmd[cmd.index("-hls_time") + 1] == "6" and cmd[cmd.index("-hls_list_size") + 1] == "600"
    assert "-reconnect" not in cmd


def test_a_cap_on_streams_at_once(tmp_path):
    sup = relay.LiveRelaySupervisor(cache_root=str(tmp_path), spawner=lambda ch, d: _Proc(),
                                    conf={"max_streams": 1})
    sup.join(IPTV, "v1")
    with pytest.raises(relay.TunerBusyError) as exc:
        sup.join(dict(IPTV, id="c9", source_id="other"), "v2")
    assert "1 live streams" in str(exc.value)


def test_diagnostics_say_what_the_relay_does_without_the_url(tmp_path):
    def spawn(ch, work_dir):
        with open(os.path.join(work_dir, "ffmpeg.log"), "w", encoding="utf-8") as fh:
            fh.write("Input #0, mpegts, from 'http://u:p@x/1.ts':\n"
                     "  Stream #0:0[0x100]: Video: h264 (High), yuv420p, 1920x1080, 29.97 fps\n"
                     "  Stream #0:1[0x101]: Audio: ac3, 48000 Hz, 5.1\n"
                     "[http @ 0x1] Will reconnect at 1234 in 1 second(s), error=Connection reset by peer.\n")
        for i in range(3):
            with open(os.path.join(work_dir, f"seg_{i:05d}.ts"), "wb") as fh:
                fh.write(b"x" * 375_000)
        return _Proc()

    sup = relay.LiveRelaySupervisor(cache_root=str(tmp_path), spawner=spawn, conf={})
    sup.join(IPTV, "v1")
    d = sup.diagnostics("c1")
    assert d["running"] and d["encoder"] == "copy" and d["segments"] == 3
    assert d["bitrate_kbps"] == 1000          # 375 kB every 3 s
    assert d["source"]["video"].startswith("h264") and d["source"]["audio"].startswith("ac3")
    assert d["source"]["errors"] and "u:p" not in str(d)


def test_a_cache_folder_that_cannot_be_written_is_refused(tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert ps.check_writable(str(tmp_path / "ok")) is None
    assert ps.check_writable(str(blocker / "sub"))
