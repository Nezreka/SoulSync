"""amazon's public t2tunes proxy is gone (#1300).

enrichment starts paused unless someone runs their own instance, and settings
can't offer it as a download source anymore.
"""

import re
from pathlib import Path

import pytest

from core.amazon_client import amazon_enrichment_should_run, amazon_host_configured

_ROOT = Path(__file__).resolve().parents[1]


def _read(rel: str) -> str:
    return (_ROOT / rel).read_text(encoding="utf-8", errors="ignore")


class _Cfg(dict):
    def get(self, key, default=None):
        return super().get(key, default)


def test_fresh_install_stays_paused():
    assert amazon_enrichment_should_run(_Cfg()) is False


@pytest.mark.parametrize("base", [
    None, "", "https://t2tunes.site", "https://t2tunes.site/", "http://T2Tunes.site/api",
    "https://www.t2tunes.site",
])
def test_an_opt_in_on_the_dead_host_goes_back_to_paused(base):
    cfg = _Cfg(amazon_enrichment_paused=False)
    if base is not None:
        cfg["amazon.base_url"] = base
    assert amazon_enrichment_should_run(cfg) is False


def test_a_self_hosted_instance_still_runs():
    cfg = _Cfg({"amazon_enrichment_paused": False, "amazon.base_url": "http://192.168.1.5:8080"})
    assert amazon_enrichment_should_run(cfg) is True


def test_a_self_hosted_instance_still_respects_pause():
    cfg = _Cfg({"amazon_enrichment_paused": True, "amazon.base_url": "http://192.168.1.5:8080"})
    assert amazon_enrichment_should_run(cfg) is False


@pytest.mark.parametrize("base, expected", [
    (None, False), ("https://t2tunes.site", False), ("http://192.168.1.5:8080", True),
])
def test_only_a_self_hosted_instance_counts_as_configured(base, expected):
    """the native enrichment sweep walks every "configured" provider; the dead
    default host cost 50 errors per run and never matched once."""
    cfg = _Cfg() if base is None else _Cfg({"amazon.base_url": base})
    assert amazon_host_configured(cfg) is expected


def test_enrichment_status_asks_the_host_check():
    block = _read("web_server.py").split("configured_checks = {", 1)[1].split("\n    }", 1)[0]
    assert "'amazon_enrichment': lambda: _amazon_host_configured(config_manager)" in block


def test_boot_asks_the_gate():
    src = _read("web_server.py")
    block = src.split("amazon_worker = AmazonWorker(", 1)[1].split("except Exception", 1)[0]
    assert "_amazon_enrichment_should_run(config_manager)" in block
    assert "amazon_enrichment_paused', True" not in block


def test_amazon_is_not_a_pickable_download_source():
    # the registry and the pool's groups are React now (SETTINGS_PORT.md
    # steps 7a and 7b); settings.js no longer has a copy
    model = _read("webui/src/features/settings/tabs/sources-model.ts")
    js = _read("webui/src/features/settings/shell.ts")
    index = _read("webui/index.html")
    assert "const HYBRID_SOURCES" not in js
    hybrid = re.findall(r"id: '([a-z_]+)'", model.split("HYBRID_SOURCES", 1)[1].split("];", 1)[0])
    assert hybrid and "amazon" not in hybrid
    groups = model.split("export const DLCHAIN_GROUPS", 1)[1].split("];", 1)[0]
    assert "'amazon'" not in groups
    # the legacy primary/secondary pair only ever offered these
    legacy = model.split("const LEGACY_SELECT_SOURCES", 1)[1].split("];", 1)[0]
    assert "'amazon'" not in legacy
    assert '<option value="amazon"' not in index
    assert 'id="amazon-download-settings-container"' not in index


def test_a_saved_chain_naming_amazon_drops_it_on_load():
    model = _read("webui/src/features/settings/tabs/sources-model.ts")
    assert "export const RETIRED_DOWNLOAD_SOURCES = new Set(['amazon'])" in model
    fn = model.split("export function musicFromSettings(", 1)[1].split("\n}", 1)[0]
    # both the chain and the legacy primary/secondary pair, and the mode
    assert fn.count("!RETIRED_DOWNLOAD_SOURCES.has(id)") == 2
    assert "RETIRED_DOWNLOAD_SOURCES.has(savedMode) ? 'soulseek' : savedMode" in fn
    # and the next save writes the chain that works
    load = model.split("    load(settings) {", 1)[1].split("\n    },", 1)[0]
    assert "if (cleaned) {" in load and "store.patch('download_source'" in load


def test_resume_asks_the_host_check():
    """#2631: resuming from the dashboard with no self-hosted url started a
    worker that errored once per artist for hours."""
    src = _read("web_server.py")
    reg = src.split("id='amazon', display_name='Amazon Music'", 1)[1].split("),", 1)[0]
    assert "pre_resume_check=_amazon_resume_pre_check" in reg
    fn = src.split("def _amazon_resume_pre_check", 1)[1].split("\ndef ", 1)[0]
    assert "_amazon_host_configured(config_manager)" in fn
    assert "return (400," in fn


def test_running_worker_pauses_itself_on_the_dead_host(monkeypatch):
    from core import amazon_worker as aw
    w = aw.AmazonWorker.__new__(aw.AmazonWorker)
    w.paused = False
    w.should_stop = False
    w.current_item = None
    import threading
    w._stop_event = threading.Event()
    w._empty_streak = 0
    calls = []
    monkeypatch.setattr(aw.AmazonWorker, "_host_ok", staticmethod(lambda: False))

    def _next():
        calls.append(1)
        return None
    w._get_next_item = _next

    def _sleep(ev, secs):
        w.should_stop = True
    monkeypatch.setattr(aw, "interruptible_sleep", _sleep)
    w._run()
    assert w.paused is True
    assert calls == []   # never asked the queue, so never hit the host


@pytest.mark.parametrize("code", [520, 522, 524, 530])
def test_cloudflare_origin_errors_are_an_outage(code):
    from core.outage import is_source_outage
    assert is_source_outage(RuntimeError(f"HTTP {code} for https://t2tunes.site/api/amazon-music/search"))
