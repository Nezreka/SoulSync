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
