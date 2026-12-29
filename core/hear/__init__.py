"""Hear: hold your phone up and your own server says what's playing.

fpv1.py is the fingerprint (the reference, unchanged), extract.py makes it
without a whole mix in memory, worker.py does the library in the background,
client.py talks to the MetaSync that keeps the fingerprints, and sessions.py
listens (api/hear_routes.py).

what SoulSync keeps itself is only which song was done (store.py). what a
phone heard stays in memory and is gone when the answer is there.
"""

from core.hear.fpv1 import FORMAT_VERSION

__all__ = ["FORMAT_VERSION"]
