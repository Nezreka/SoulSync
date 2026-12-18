# Review a Kometa configuration

In Collection Studio open the More menu and choose **Review Kometa configuration**.
Choose the folder containing config.yml or config.yaml. A ZIP preserves paths too.
Individual YAML files work for a flat configuration. The reader accepts up to 512
UTF-8 YAML files, 2 MiB per file and 16 MiB total. ZIPs are limited to 32 MiB.
Select a configuration folder directly to skip large artwork libraries.

The browser reads the selected YAML locally. It never fetches remote references.
Keep your existing Kometa job and backups. No definitions, schedules, artwork,
memberships or server settings are applied.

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
Missing results may reflect an unavailable section. No adoption is performed.

**Download full report** includes all rows regardless of filters. Treat it as
private because paths, titles, schedule labels, key names and Plex IDs may be
sensitive. It does not contain the source documents and cannot restore them.
