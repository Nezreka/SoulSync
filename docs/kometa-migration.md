# Move from Kometa to SoulSync

Two steps: a review that only reads, then a move that you start yourself.

## Review your configuration

In Collection Studio open the More menu and choose **Review Kometa configuration**.
Choose the folder containing config.yml or config.yaml. A ZIP preserves paths too.
Individual YAML files work for a flat configuration. The reader accepts up to 512
UTF-8 YAML files, 2 MiB per file and 16 MiB total. ZIPs are limited to 32 MiB.
Select a configuration folder directly to skip large artwork libraries.

The browser reads the selected YAML locally. It never fetches remote references.
Nothing is changed by the review. Keep your Kometa job and a backup until you
have moved what you want to move.

- Referenced means a matching source was found for a configuration entry.
  It does not guarantee that Kometa would run it. Check schedules and conditions.
- Local file and folder paths resolve from the config directory, including
  config/ and /config/ paths. Folder references cover immediate children.
  Supply local defaults under defaults/ for default and legacy pmm references.
- The inventory includes templates, playlists, overlays, metadata, dynamic and
  static collections. Template keys are hints. Variables and conditions are
  not evaluated. Check source warnings and unrecognized keys against the YAML.
- Unreferenced definitions in archive or backup directories are marked archived
  by directory name. Missing references may change these classifications.

**Compare with Plex** requests the current collection list from SoulSync.
Map renamed libraries by section. Only an exact title in the selected section
can produce a candidate. Review IDs, member counts and ownership manually.
Missing results may reflect an unavailable section.

**Download full report** includes all rows regardless of filters. Treat it as
private because paths, titles, schedule labels, key names and Plex IDs may be
sensitive. It does not contain the source documents and cannot restore them.

## Move the collections

At the end of the review choose **Move to SoulSync**. It works on collections
that are in Plex already, one at a time or all at once.

- They stay the same collections in Plex, with their posters, names, order and
  members. Nothing is made twice and nothing is deleted.
- You see what would change for each one first. Afterwards there is an undo.
- A title that comes from a template has to be confirmed by you.
- When it's done you get the lines to take out of Kometa's files. Until you do
  that, Kometa goes on changing the same collections.

What stays as it is:

- Packs for genres, studios, networks, decades and people are smart collections.
  Plex keeps filling them by itself, with Kometa or without. A genre that is new
  in your library gets no collection of its own from SoulSync.
- Collections of single seasons or episodes, and settings SoulSync doesn't have.
  Each one says why.
- Playlists, overlays and metadata.
