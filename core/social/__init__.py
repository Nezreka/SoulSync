"""MetaSync Social, the SoulSync side (design-metasync-social.md §7).

snapshots.py builds the §3.1 stats_snapshot from a profile's own
listening history; metasync_social.py talks to the local MetaSync node
(SoulSync never calls SIN directly); presence.py is the strictly gated
Now Playing hook; telemetry.py is the local comparative math (Taste
Match, In Their Rotation, Genre Lift, Obscurity, Blend) that works the
same for household profiles with no node at all.
"""
