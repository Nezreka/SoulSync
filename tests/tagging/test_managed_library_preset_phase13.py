"""Phase 13 tests: 'Managed library' onboarding preset."""

from __future__ import annotations

from core.metadata import managed_library_preset as MLP


class _MemoryConfig:
    def __init__(self, initial=None):
        self.data = dict(initial or {})

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value


def test_managed_library_preset_apply_exclude_and_individual_toggle():
    cfg = _MemoryConfig()
    before = MLP.describe_managed_library_preset(cfg)
    assert before["fully_applied"] is False
    assert before["already_set_count"] == 0
    assert before["total"] == len(MLP.MANAGED_LIBRARY_PRESET_SETTINGS)

    # Apply preset while excluding ReplayGain (user opt-out during setup).
    res = MLP.apply_managed_library_preset(
        cfg, exclude_keys=["repair.jobs.replaygain_filler.enabled"]
    )
    assert res["success"] is True
    assert "repair.jobs.replaygain_filler.enabled" in res["skipped"]
    assert "repair.jobs.album_tag_consistency.enabled" in res["applied"]
    assert cfg.get("repair.jobs.replaygain_filler.enabled") is None
    assert cfg.get("repair.jobs.album_tag_consistency.enabled") is True
    assert cfg.get("metadata_enhancement.single_to_album") is True
    assert cfg.get("metadata_enhancement.album_art_order") == ["itunes", "deezer", "caa", "audiodb"]
    assert cfg.get("metadata_enhancement.atomic_publish") is True

    # Apply full preset, then toggle one option off independently.
    MLP.apply_managed_library_preset(cfg)
    after = MLP.describe_managed_library_preset(cfg)
    assert after["fully_applied"] is True

    cfg.set("metadata_enhancement.single_to_album", False)
    toggled = MLP.describe_managed_library_preset(cfg)
    assert toggled["fully_applied"] is False
    assert toggled["already_set_count"] == toggled["total"] - 1
    assert cfg.get("repair.jobs.missing_lyrics.enabled") is True


def test_the_presets_jobs_run_and_stay_on_after_a_restart(tmp_path):
    """#3035: On in the preset, "Switched off" under Automations, and off
    again after the next start"""
    from types import SimpleNamespace

    from core.automation import migrate_repair_jobs as M
    from core.repair_worker import RepairWorker
    from database.music_database import MusicDatabase

    db = MusicDatabase(str(tmp_path / "library.db"))
    armed = []
    engine = SimpleNamespace(schedule_automation=armed.append, cancel_automation=lambda _id: None)
    cfg = _MemoryConfig()
    M.ensure_repair_job_automations(engine, db, cfg)
    jobs = ("album_release_year_repair", "metadata_gap_filler")
    row = lambda job: M._find_system_automation(db, 1, job, "run_repair_job")  # noqa: E731
    assert not any(row(job)["enabled"] for job in jobs)
    armed.clear()

    worker = RepairWorker.__new__(RepairWorker)
    worker.db, worker._config_manager, worker._automation_engine = db, cfg, engine
    MLP.apply_managed_library_preset(cfg, exclude_keys=["repair.jobs.replaygain_filler.enabled"],
                                     set_job_enabled=worker.set_job_enabled)

    for job in jobs:
        assert cfg.get(f"repair.jobs.{job}.enabled") is True
        assert row(job)["enabled"] and row(job)["id"] in armed
    left_out = row("replaygain_filler")
    assert left_out["id"] not in armed

    M.ensure_repair_job_automations(engine, db, cfg)      # the next start
    shown = {i["key"]: i["already_set"] for i in MLP.describe_managed_library_preset(cfg)["settings"]}
    assert all(shown[f"repair.jobs.{job}.enabled"] for job in jobs)


def test_the_route_hands_the_preset_the_workers_switch(monkeypatch):
    import inspect

    import api.library_v2 as v2
    source = inspect.getsource(v2)
    start = source.index("def lib2_managed_library_preset")
    assert "set_job_enabled=worker.set_job_enabled" in source[start:start + 1600]
