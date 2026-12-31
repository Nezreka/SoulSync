"""Offline camera comparisons using synthetic frame counts."""

from io import StringIO

import pytest

from scripts.benchmark_game_latency import COLUMNS, compare


def trials(rows):
    return compare(StringIO(",".join(COLUMNS) + "\n" + rows))


@pytest.mark.parametrize(("source", "client"), [("pc", "moonlight"), ("playstation", "chiaki"), ("emulator", "direct")])
def test_matching_setup(source, client):
    row = f"wired,{source},{{}},240,10,{{}}\n"
    samples = row.format("soulsync", 22) * 28 + row.format("soulsync", 34) * 2
    samples += row.format(client, 19) * 30
    result, = trials(samples)
    assert result["soulsync"] == {"trials": 30, "median_ms": 50.0, "p95_ms": 100.0, "p99_ms": 100.0}
    assert result["median_difference_ms"] == 12.5
    assert result["p95_difference_ms"] == 62.5
    assert result["small_sample"] is False
    assert result["p99_small_sample"] is True


def test_tail_latency_uses_nearest_rank():
    rows = "lan,pc,soulsync,1000,0,12\n" * 98 + "lan,pc,soulsync,1000,0,55\nlan,pc,soulsync,1000,0,90\n"
    result, = trials(rows + "lan,pc,moonlight,1000,0,10\n" * 100)
    assert result["p99_small_sample"] is False
    assert result["p95_difference_ms"] == 2
    assert result["p99_difference_ms"] == 45


def test_small_sample_and_negative_difference():
    result, = trials("wifi,pc,soulsync,240,12,20\nwifi,pc,moonlight,240,22,34\n")
    assert result["small_sample"] is True
    assert result["median_difference_ms"] == pytest.approx(-1000 / 60)


@pytest.mark.parametrize("other", [
    "wan,pc,moonlight,240,1,3", "lan,pc,moonlight,120,1,3", "lan,pc,chiaki,240,1,3",
    "lan,pc,moonlight,nan,1,3", "lan,pc,moonlight,240,8,3", "lan,pc,moonlight,240,1,",
])
def test_no_mixing_or_bad_frames(other):
    with pytest.raises(ValueError):
        trials(f"lan,pc,soulsync,240,0,8\n{other}\n")
