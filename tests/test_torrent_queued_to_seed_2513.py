"""#2513: a torrent that finished downloading but waits for a seed slot (the
client's "max active uploads / torrents" limits, which 20-30 grabs at once
hit right away) is done, not queued: qBittorrent queuedUP, Transmission's
queued-to-seed, and deluge's Queued at 100% all read "seeding", so the music
side imports it instead of waiting out its poll and failing it as stalled.
a torrent queued to download is still queued."""
from core.torrent_clients.deluge import _map_state as deluge_map
from core.torrent_clients.qbittorrent import _map_state as qbit_map
from core.torrent_clients.transmission import _map_state as trans_map


def test_qbittorrent_queued_to_seed_is_done():
    assert qbit_map("queuedUP") == "seeding"
    assert qbit_map("stalledUP") == "seeding"     # seeding with no peers: also done
    assert qbit_map("queuedDL") == "queued"


def test_transmission_queued_to_seed_is_done():
    assert trans_map(5, 1.0) == "seeding"
    assert trans_map(3, 0.2) == "queued"          # queued to download


def test_deluge_queued_at_100_percent_is_done():
    assert deluge_map("Queued", 1.0) == "seeding"
    assert deluge_map("Queued", 0.4) == "queued"
