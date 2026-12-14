"""SoulSync — isolated GAMES core package.

Holds the games pillar's layer-1 identity machinery (DAT ingestion, hash
scanning, import/organize — docs/design-games.md §3, §11 P0) and the
P1a catalog-enrichment services (IGDB / ScreenScraper / libretro
clients, the art cache, enrichment, catalog search). Music and video
never import this package; this package never imports their database
layers.
"""
