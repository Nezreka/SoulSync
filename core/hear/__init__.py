"""Hear: song identification by fp v1 spectral landmarks (design-hear.md).

SoulSync's half of Hear: the one fp v1 extractor (fpv1.py, vendored from
the P0 reference implementation), the background scan that fingerprints
the library and hands the blobs to the paired MetaSync node
(worker.py), the node client (client.py), and the in-memory identify
sessions the app talks to (sessions.py, served by api/hear_routes.py).

The node stores the blobs and answers asks; SoulSync never stores a
fingerprint blob of its own, only per-track scan state (store.py).
Audio from a capture is never persisted: sessions hold it in memory
and discard it when the session ends (design section 7).
"""

from core.hear.fpv1 import FORMAT_VERSION

__all__ = ["FORMAT_VERSION"]
