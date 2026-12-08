"""background work that steps aside for streams: the governor decides, and
``proc.run`` runs a job's ffmpeg where it can be paused on the spot."""

from .governor import HEAVY, MEDIUM, NETWORK, Governor, get_governor

__all__ = ["HEAVY", "MEDIUM", "NETWORK", "Governor", "get_governor"]
