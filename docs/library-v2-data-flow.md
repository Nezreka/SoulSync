# Library v2: who writes, who reads

This is the rule every Library v2 feature follows, and the rule a new one has
to follow. It exists because the same bugs kept coming back: a tool that asked
a provider on its own got a different answer than the catalogue held, the
user's own values lost to it, and each report got its own patch.

It binds everybody who changes the library's code, a person or an agent.
Two sections come first: "The rule", and "Is this really it?" for anything
that matches, writes or takes off an id. The code points back here where these
rules are kept, and tests hold it to them. A change that needs another rule
changes it here, in its kernel and in that kernel's tests, all in the same
commit. Code that goes around a rule is a bug, also when it works for the case
at hand.

## The rule

**The catalogue is the truth.** The `lib2_*` tables hold what the library
knows: artists, releases, tracks, files, provider ids, credits, the user's own
values. Everything else (tags on disk, a media server, a provider's live
answer) is a source that gets written INTO the catalogue, or a projection that
is written FROM it.

**No band-aid fixes.** A reported case is a symptom of a rule that decided
wrong. The fix changes that rule where it lives (the kernel, the healer, the
fetcher that owns the question), so every case of its kind is decided right,
not just the one in the report. Not acceptable as a fix:

- a check in one caller that the other callers of the same question lack
  ("only this repair filters out ghost rows")
- a branch for the reported name, separator or shape that the general rule
  does not explain
- a caller deciding on its own after the kernel answered ("the kernel said
  whole, but here we cut at the first piece anyway")
- a caller handing data to a kernel at the wrong evidence level (catalogue
  rows passed as names the context vouches for)

If the right rule cannot be stated in one sentence that also covers cases
nobody reported, the fix is not done. The report becomes a test in the
kernel's corpus, next to a test of the general rule (a hostile case: the
same shape with other names).

## Three responsibilities, one catalogue

Library Overhaul separates three operations. A job can orchestrate them, but
must delegate each operation to its existing owner:

| Responsibility | Reads | Writes | Existing examples |
|---|---|---|---|
| Fetcher / ingestion | providers, imported files, server observations | stored provider evidence, ids, source metadata and provenance | enrichment workers, `provider_credits.ensure_track_credits` |
| Healer | catalogue, stored evidence, user intent and locks | corrected catalogue identities, relationships and metadata | `native_enrich.heal_combined_artist`, Split Artists, the credit healers |
| Projection writer | committed effective catalogue | file tags, file names and folders, tag/path observations | the Re-tag job, the Reorganize job |

A healer is the intermediate stage: it may request a scoped fetch when its
stored evidence is insufficient, then read again. It applies the shared
identity decision and persists the correction. It never writes file tags or
moves files itself. A tag writer does not infer a different artist from a
live provider response or repair a catalogue identity as a side effect.

**The default healer operation changes only the catalogue.** Dry run reports a
proposed catalogue correction as a finding. Applying it commits the correction;
it need not run any projection immediately. Later tag validation and path-drift
jobs compare files with the corrected catalogue and can generate their own
findings or apply their normal automation policy.

**A healer hands its changes to the projection jobs, it doesn't run them.**
After the catalogue transaction commits, it may ask the repair worker to run
Re-tag and / or Reorganize scoped to the files of the tracks it changed
(`RepairWorker.request_projection(track_ids, retag=..., reorganize=...)`).
Those jobs then act by their own settings: by default they file findings,
they write only when the user switched their automatic mode on, and they
apply their own rules (hand-set values, hand-tagged files, locks, history).
A job the user switched off is not run (#1207), and a request waits out the
maintenance pause; whether a heal asks at all is the healer's own setting
(Split Artists: Request Re-tag / Request Reorganize). Compatible file
requests for one job add up to one run. When a request only allows findings,
the combined run keeps that restriction. If a projection
fails or waits, the corrected catalogue stays, and the next run of the job
finds the same files again.

**What the job promised the user picks the road.** A heal that says "the
library changes, the files follow" (Split Artists, the release repair, their
findings) asks, as above. A finding or a job setting that says "this goes
into the file" (apply a BPM, Fix Unknown Artists' "fix file tags") hands the
projection writer exactly that change, `retag.write_approved(db, tracks,
fields)` or the Reorganize queue, so the file changes now and through the
writer's own rules (hand-tagged files, locks, the library path resolver).
Neither road has a tag codec or a file mover in the job.

For a full orchestration, dependency order is fetch -> heal/commit -> optional
Reorganize/Rename -> optional Retag. Independent jobs can run on their normal
schedule because they all derive the same intended state from the catalogue.
No healer silently renames files, and no requirement exists to run every step.
If a selected album field affects sibling tracks, validate the shared scope
before changing it; a track-level repair must not rewrite unrelated albums.

**Detection follows the same rule as the fix.** A healer finds its subjects
in the catalogue, not in the files. A job that detects from file tags or
folder names but heals the catalogue reports the same subject again until a
projection job has run (and forever while that job is in dry run). A file
that disagrees with the catalogue is the projection job's finding.

Scoped operations already available:

- `provider_credits.ensure_track_credits(db, track_id, services, artist_hints=...)`:
  fetch and store a track's provider credits from every configured credit
  source (`credit_services()`), matching it first when necessary: by ISRC at
  MusicBrainz, under the album's artist, then under each hint (the parts of a
  combined artist)
- `native_enrich.enrich_native_entity_all_services(conn, type, id, services=...)`:
  ingest provider identities for one entity
- `various_artists_guard.queue_findings_followup(conn, track_ids, reason=...)`:
  for a heal at start, before the repair worker runs: the files wait and the
  worker hands them to Re-tag and Reorganize as a findings-only run
- `tag_cache.fetch_tag_snapshot(conn, file_id, path)`: read one file's tags
  through the canonical engine and store the snapshot, for a healer whose
  file was never read (`tag_cache.album_artist_of` reads a stored album
  artist and fetches only when needed)
- `native_enrich.heal_combined_artist(conn, artist_id, names, lead=...)`: the
  one catalogue split of a combined-credit artist (locks, hand-set names,
  watches, aliases); returns the track and album ids it changed. The caller
  owns the transaction
- `RepairWorker.request_projection(track_ids, retag=..., reorganize=...)`:
  queue the projection jobs scoped to those tracks' files
- `run_job_now(job_id, scope={'file_paths': [...]})`: a scoped run of any
  job that declares `supports_file_scope`
- `follow.follow_approved(context, track_ids, fields, reorganize=...)`: the
  approved road in one call: `retag.write_approved` for exactly `fields`,
  and the albums to the Reorganize queue for files in SoulSync's own folders
- `retag.write_approved(..., clear=[...])`: take an identity tag the
  catalogue no longer holds (a rejected MusicBrainz id) out of the files
- `tag_cache.stored_snapshot(conn, file_id, path, tags_json, need=..., budget=...)`:
  a file's stored tag snapshot, read once through the snapshot fetcher when
  it was never read or predates a key the caller needs (`source_ids`)
- `retag.stored_differences(conn, track_id, snapshot, fields)`: Re-tag's own
  comparison of a stored snapshot with the catalogue, for a job that checks a
  few fields of many files without opening them
- `release_credit.ensure(db, album_ids, limit=...)`: ask the provider whose
  release each album is (its own title and credited artists, by release id)
  and store the answer, "it names nobody" included (asked once more after
  three days); the readers are below. A provider that is down or paused gave
  no answer: nothing is stored, the release waits and the others are asked
- `mb_recordings.recording_answer(conn, track_id, mbid, client)`: what
  MusicBrainz says a recording id is, stored and reused
- `original_dates.ensure_original_dates(conn, album, tracks, client, per_track=...)`:
  when the album (and a compilation's songs) first came out, stored as a
  provider snapshot and in `original_release_date`; `mb_reconcile` fills the
  album's from the release group it matches


Split Artists is the reference: it scans library artists, decides with the
credit kernel (stored credits, the credit fetcher on request, album anchors,
identified artists, keep-whole names), heals through `heal_combined_artist`,
and requests Re-tag and Reorganize for the affected files. It has no tag
codec, no file mover and no provider search of its own.

**One job splits an artist: Split Artists.** No importer, enrichment pass
or other healer splits a combined artist. One that meets a name reading as a
list hands it over, `RepairWorker.request_split(artist_ids)` (or
`repair_worker.request_artist_split` outside a job), the way healers hand
files to Re-tag and Reorganize: the reconcile, the local credit pass, the
collaboration ghost clean-up and the step after a download all do. The
legacy import preserves ambiguous separators such as commas, ampersands and
slashes. Explicit guest markers, lowercase spaced `x`, `×`, semicolons and
pipes separate credits at import.

**Automatic splits require provider confirmation.**
`native_enrich.split_confirmed(conn, artist_id, parts)` uses
`artist_credit.credits_confirm` to check that one stored provider list credits
all the proposed artists on the same track.
Names (a ";", the album's artist inside the name, parts the library knows)
only propose a split. A split it cannot confirm is a finding the user
confirms on the finding itself; Fix All and live mode leave it alone. A
confirmed split of a ghost (a credit no album belongs to and nobody watches)
is applied on its own, dry run or not (Heal Ghosts, on by default); anything
else follows dry run.

**Credit sources** are the providers whose track lookup gives a real artist
list with ids: Spotify, Deezer, MusicBrainz, Tidal, Discogs, JioSaavn
(`provider_credits.CREDIT_SOURCES`). Each client reads its own format in
`track_artist_credits(track_id)` into `[{"id", "name"}]`. A source that only
has a string ("A & B") or one name is not evidence of who is on a track. A
one-artist answer is stored too: it is what keeps a band whole. The lists
come in with the data: a download keeps the list its source gave (two or more
artists with ids; a search result often names only the main artist), every
track-matching enrichment worker keeps the list of a track it matched
(`provider_credits.keep_match_credits`), and the credit fetcher asks for the
rest on request. Discogs supplies credits through release tracklists.

When a needed scoped operation is absent, extend its existing owner rather
than create another tag writer, rename planner, provider search or identity
rule inside a job. **A new bug gets a general correction to the owning layer
and a regression test, not another caller-specific exception.**

## Why

- **One truth, one answer.** When a tool asks a provider on its own, the
  library page shows one value and the tool acts on another. The reorganize
  planner did this until it moved files after a live tracklist and had to be
  patched three times (`_keep_user_casing` twice, `_keep_user_year`) to keep
  the user's own values. It now reads the catalogue and nothing else.
- **What one reader learns, every reader has.** A credit list the Split
  Artists job made the writer fetch is a stored snapshot: the artist pages,
  the healers and the next job run read it without asking again.
- **The user's values win.** Writers respect locks
  (`locks.blocks_entity`) and readers read through `project_metadata`, so a
  hand-set title or name is the one on disk and on the page.
- **Offline and fast.** A plan, a preview or a scan that only reads the
  catalogue needs no network and cannot time out on a provider.

## One question, one kernel

The same question gets one function, used everywhere. Before writing a helper,
search for the kernel. The ones that exist:

| Question | Kernel |
|---|---|
| is this artist string one act or several? | `core/matching/artist_credit.decide_credit` |
| who leads a release credited to this string (its folder, its album artist tag, whose album it is)? | `core/matching/artist_credit.release_lead` (the import calls it `collab_artist.collab_primary`) |
| whose release is this album? | `core/library2/release_credit` (`credited_to`, `owner_named`; Re-tag: `vouched`). A person's word, then the provider of the release id the row carries, then the files' tags. A file's album artist never outvotes the first two |
| is this album or song a provider found by its title the library's? | `core/library2/whose` (`whose_album`, `whose_song`), asked through `core/library2/ours`: `pick` for a list of answers, `on_its_album` for a song, `refuses` for a stored id. The artist by name or id, or the songs on disk by title and length; a song also by the isrc of its file and its length. What can't be told is no match, and a stored one stays. A match somebody made by hand is never doubted (`hand_back.chosen_by_hand`). A stranger's goes with everything it brought (`hand_back`), and matches made before that rule are checked once at a start (`match_repair`) |
| is this as long as that recording? | `core/matching/recording_length` (`same_length`, `durations_compatible`): three seconds at most, one value for every source, AcoustID, playlists, the wishlist and the duplicate checks. A length nobody knows says nothing. How far a download may be off before it is refused is another question and stays with the import checks. `tests/matching/test_recording_length.py` lists who may have a value of their own, and why |
| is a source's song the recording on disk? | `core/library2/whose.its_recording`. The right artist is not enough: their own remix, live take or instrumental has all the right names. A title that names a version neither the file nor its album speaks of is another recording, and so is another length once a second source has the file's. A file that none of its sources has may be the odd one itself, so that is no answer. `whose_song` asks it for every match, new or stored, and the refresh before it writes. The place on the album's release is no excuse: that may be the edition with the long cuts. The MusicBrainz search asks for the file's isrc before the name, and holds every answer, one from its cache too, to the file's length |
| which MusicBrainz recording is a library song? | `core/musicbrainz_worker.match_song`, with what `library_song` knows of it: the singer before the album's artist, the artist's id, the isrc, the length of the file. The worker and the Metadata Gap Filler both ask it, so a proposal is what the worker would match. The first hit of a search is none |
| which page of a source is this artist's? | `core/library2/whose_artist` (`which_page`), asked through `core/library2/artist_page_search.settle` by every worker and the Enrich button. The page the most of their releases speak for: the ones our matched songs name, and the ones on the page that the library has or another proven source lists. As much for one as for another is none. An empty second page of the same name is a leftover of the source. A page another artist holds goes to the one more speaks for. What was on a page once looked at is remembered (`lib2_artist_pages`), so nothing is asked twice |
| what does the library know about an artist it holds, for each source he is matched to? | `core/library2/whose_artist.held_artists`: his songs, releases and listed albums are read once for all sources. `held_artist` is the same for one source |
| was an artist's page at a source ever read, and is it time to ask again? | `core/library2/artist_page_reads` (`unread`). An id that can't be read just then is a match all the same, the albums wait for the artist. Metadata Check sends the artist back to the source after a day, a week and then a month at a time (`integrity.ask_for_artists`), an artist from before that was kept track of once, and one whose picture a source higher in the person's order may replace |
| does one title make another version of the other, whichever way round? | `core/library2/version_words.names_another_version`. "Ultra Slowed" is another one than "Slowed", and "Song 2" another song than "Song" (`core/text/title_match`: `another_version`, `another_number`) |
| does a store's or an upload's title name the wanted song? | `core/matching_engine.title_is_the_song`, asked for every streaming candidate. The right artist and the right length never make up for another title |
| AcoustID hears another title than the one we wanted: is the file the song? | `core/matching/audio_verification.evaluate`. A title that isn't the wanted one is only confirmed by the length. Another length: the wrong file. As long, but another song's name, or a length nobody knows: not confirmed. For a file in the library the length is the nearest one its matches give (`whose.length_at_sources`), and that only ever speaks against the file |
| may a source's title replace the row's? | `core/library2/version_words.renames`. A source spells a title, it never gives the row another name, adds to it or takes from it, unless somebody picked its release. Metadata Check gives a song or an album its name back from the history (`integrity`), except where the files on disk go by the new one |
| may this provider's date replace the album's? | `core/library2/album_facts.takes_date`. A later year never does once the album is out |
| what does the library say that contradicts the disk or its own history? | `core/library2/integrity` (`look_at_song`, `look_at_album`, `mass_changes`) |
| who wrote this value, when, and what was there before? | `core/library2/field_history` |
| which row is a provider's release already filed under, whoever leads the song at hand? | `core/library2/release_credit.album_of_release` |
| whose album does a download belong to, before it is in the library? | `core/downloads/album_context.download_contexts`, for a transfer and for a file from the staging folder. The request's own album artists, then the source its id belongs to, then the row that already holds the release (`release_credit.known_release`: by its id, else the one album of that title with this song on its list. What the row doesn't say yet, date and artists, comes from the download that filed it, `filed_release`), then the artist it was picked on, then the singer |
| is this song already in the library, asked for from another of its artists? | `core/library2/release_credit.album_with_song`: the provider's release id and track id both agree; no name or title is asked, the row with the file wins |
| two songs of one title on a release, or one song twice? | `core/library2/guest_versions.two_songs` (`entry_of`: which tracklist entry a row is). The release's own tracklist says; a title it has once is never two |
| are these two releases one? | `core/library2/catalogue_duplicates._candidate`: two trusted release ids agree and none conflicts, or one provider lists the same recordings in the same order (`_same_listing`). Titles and lengths are no proof |
| what does the library know about a name: an act, an artist, any row? | `core/library2/artist_lookup.credit_knowledge` |
| did a provider identify this artist row? (SQL) | `core/library2/artist_lookup.identified_sql` |
| is this MusicBrainz artist the library's artist? | `core/library2/musicbrainz_identity.how_it_answers`: the name of the record, or one it lists. A near miss ("Lucky White", Barry White) only when an album in the library is in that artist's catalogue. Matches made before that rule are checked once at a start (`core/library2/artist_identity_repair`), which also puts an act an old split cut back together. An id taken off stays off, whatever the files still say (`identity_history.was_taken_off`), and so does a link a person removed (`artist_merges.kept_apart`) |
| every name a credit could hold (for comparing) | `core/matching/artist_credit.split_names` |
| what credits does the library hold for a track? | `core/matching/artist_credit.stored_track_credits` |
| how alike are two strings? | `core/acceleration.ratio` (difflib's number, from Rust where the wheel is installed); against a limit, for many pairs, `core/text/title_match.bounded_ratio`. A bare `SequenceMatcher(None, a, b).ratio()` is refused by `tests/test_native_acceleration.py` |
| are these the same artist name? | `core/text/normalize.artist_name_key` (the stored `lib2_artists.name_key`). `native/src/names.rs` gives the same key for names that are ASCII once quotes and hyphens are folded: a change to the folding goes into both |
| which library artists go by this name? | `core/library2/artist_lookup.artist_ids_named` |
| the same credit, spelling aside (accents, a leading "The")? | `core/text/normalize.credit_name_key` |
| is this a Various Artists credit? | `core/imports/compilation.is_various_artists_name` |
| where does this file belong? | `core/imports/paths.build_final_path_for_track` |
| what is the value the user sees? | `core/library2/metadata_overrides.project_metadata` |
| which provider id does this entity have? | `core/library2/worker_support.stored_provider_id`, and `stored_provider_ids` for several services of one entity |
| what do a file's tags say? | `core/tag_writer.read_file_tags`. An ordinary FLAC is read by `native/src/tags.rs`, which steps over the pictures; every other file, and every write, is Mutagen's |
| the files or albums a whole-library check walks | `core/library2/maintenance_subjects` (`active_file_subject_chunks`, `active_album_subject_chunks`): 500 at a time, so a check never holds the whole library. What the songs of one batch share is read once for it (`core/library2/retag.track_contexts`) |
| are these the same recording? | `core/library2/importer.dedup_title_key` |
| is a song from elsewhere one the library has under another name of its cut ("Sandstorm" and "Sandstorm (Radio Edit)")? | `core/library2/same_cut` (`same_cut` for two titles with their lengths, `find_same_cut` for the library). Asked last, when no name fits: both lengths are known and agree. A live version, a remix or an extended mix never is |
| is one title the other plus a version qualifier ("Song (Instrumental)" and "Song")? re-tag, Make it perfect, a Full Retag and the media server sync never drop it, and the scan gives a library title back its file's qualifier (#2549) | `core/library2/version_words.drops_version_qualifier` |
| what tags does this file get? | `core/tag_writer` (via `core/library2/retag.py`) |
| does this file's stored snapshot differ from the catalogue? | `core/library2/retag.stored_differences` |
| what do a file's tags say, without opening it? | `core/library2/tag_cache.stored_snapshot` |
| where does the release place this track? | `core/repair_jobs/track_number_repair.release_numbering` |
| may this file move, or get new tags, right now? | `core/library/server_look` (`before_move`, `before_tags`, asked once for all files of a job). Navidrome follows one change between two scans, so the second one waits for a scan (#2978). Whoever writes or moves a file says so (`tagged`, `moved`) |
| when does the media server look for files that moved? | `core/library/after_moves`: one scan when nothing has moved for a while and Organize is done. Told by `server_look.moved(dst, src)`; `core/library2/scan_paths` turns the old and new folders into the ones the server scans |
| which id does the media server have for this song right now? | `core/library/live_ids` (`find_live_ids` for a playlist about to be written, `live_id` for one picked song). Jellyfin makes the id from the file's path, so a rename is a new song there. Only the same file counts, never a title |

A kernel takes what the caller knows as arguments (evidence, names the context
vouches for, lookups) and returns a decision with the step that made it. Each
caller passes its knowledge in; it does not re-implement the rules.

## Is this really it?

A title, a year, a cover or a discography is only as right as the id it was
fetched with. A wrong id looks like a good one, and every refresh writes more of
the stranger over what was right. So this is decided in one place per kind, and
it is decided before anything is written:

| What | Decided by | Asked through |
|---|---|---|
| a song | `whose_song`, `its_recording` | `Ours.song`, `honor_stored_match(ours=...)`; `_own_song` (`core/metadata/source.py`) for a download's tags |
| an album | `whose_album` | `Ours.album`, `honor_stored_match(ours=...)` |
| an artist | `whose_artist.which_page` | `worker_support.match_artist`, `artist_page_search.settle` |
| how long the same recording may be off | `recording_length.same_length` | the same function everywhere |

The rules these keep:

1. **The file on disk decides, not the name.** The isrc in the file, then title,
   version and length. For an artist: the songs and releases the library has.
   The right name with another length or another version is another recording.
2. **Three seconds.** Two lengths are one recording's when they are at most
   that far apart (`SAME_RECORDING_MS`). No source, job or check has a value of
   its own.
3. **Proof goes before names.** An isrc, or a match the songs on disk prove,
   beats every name. A name alone is only enough when there is one of that
   name and nothing speaks against it.
4. **Sources are compared.** Whether an artist's page at one source is theirs is
   told by the releases on it: the library's own, and those another source
   lists on a page that is theirs beyond doubt. An unproven page proves
   nothing about another one, two wrong ones would confirm each other.
5. **Never the last one that answered.** One matched song doesn't change an
   artist's id. It is a vote, the votes are counted, and a tie is no answer.
6. **Not sure is no match.** An empty id is asked for again, a wrong one spreads.
   An id that is there stays until something speaks against it.
   A title or a name in another script speaks neither for nor against it. There
   the place and the length speak: a song at its place and as long is never
   another one, and as long to the second it is the one, unless somebody we can
   read is credited with it.
7. **A wrong match goes with all it brought.** Through `hand_back`, never by
   emptying the id: its cover, date, genres, tracklist and discography are the
   stranger's too. Then the right one is looked for.
8. **What a person chose is never doubted** (`hand_back.chosen_by_hand`).
9. **Whoever finds a doubt asks, whoever owns the question decides.** Metadata
   Check reads and sends an artist back to the source's worker
   (`integrity.ask_for_artists`); it picks no id itself.

A new source or worker: its songs and albums through `Ours`, its artists through
`match_artist`, what it writes into a file through `_own_song`, and `ours.said(...)` stored with a song's match, so that anybody
can tell later which recording it was. A source that can list an artist's
releases gets a reader in `artist_page_search._LISTS`.

`tests/library2/test_one_way_to_an_id.py` and
`tests/matching/test_recording_length.py` fail when somebody goes around this.

## Evidence before names

When a decision can be made from data or from a name, data wins. Such a
decision is one chain of steps, most trusted first, and the first step that
knows decides:

1. what a provider recorded for this entity (a stored credit list, an id)
2. what the writer stores for it on request (scoped, as above)
3. what this context vouches for (the album's artist, the artist a download
   was for)
4. what the library knows (an identified artist, a known act)
5. a weaker name check, only where the caller opts in
6. a lossless default: when nothing knows, nothing is changed

Step 6 matters: an unknown "A & B" stays one credit. A later match can still
split it; a wrong split leaves artists behind that nothing can merge reliably.

Separators describe syntax, not identities. Before cutting, preserve complete
artist spans backed by stored provider credits or contextual names. For
example, a partial credit list naming "Boy Meets Girl" protects that entire
name inside "Boy Meets Girl feat. X", even though `meets` is a separator.
The whole string and each smaller piece run through the same recursive
decision function. There is no separate pre-cut decision engine. After a
cut, every remaining piece goes through the same evidence checks, including
the same optional weaker name checks. A stored artist span remains intact
when embedded in a longer credit; tests cover that property across separators.
The names in a proposed split must have actual separators between them:
"Nova" and "Vale" do not explain "NovaVale".

A catalogue row's existence is weaker than a contextual anchor: an old
"Drake feat. Rihanna" row must not hide Rihanna when the album context names
Drake. A provider credit explicitly naming the whole string as one artist
still takes precedence. Keep both cases covered by regression tests.

What a separator needs before it cuts, and what keeps a name whole, is one
table in the credit kernel, the same for every caller:

| Separator | Cuts | Kept whole by |
|---|---|---|
| `feat.`, `ft.`, `featuring`, `;`, a spaced `\|` or `/` | always, and they apply to all that stands before them ("Tyler, The Creator feat. Kali Uchis": the main act keeps its comma) | a provider list, the user's keep-whole name, or a name the context vouches for spanning it; a library row by the whole name is no proof (old name matches gave ghost rows ids) |
| a spaced lowercase `x`, `×` | yes, between the two names beside it; never into a piece that holds a comma ("Marshmello, SOB x RBE" is Marshmello and SOB x RBE; next to a comma the x is left to the evidence) | as above, and a library artist: x sits inside acts' names ("A1 x J1") |
| `,`, `&`, `+`, an unspaced `/` | when evidence makes up the pieces: a provider list, a name the context vouches for, an identified act, or (where the caller opts in, `min_runs`) two library artists | anything that names the whole as one act; inside a list, a span the library knows as one act stays one piece ("Krept & Konan, Abra Cadabra" next to library artists Krept and Konan) |
| a spelled-out `and`, `with`, `w/`, `vs.`, `pres.`, `meets` | only when every piece is an artist by evidence: a provider list on the track, a vouched name, a keep-whole name, or a library artist ("Penny and Sparrow" next to a solo "Penny" stays whole) | as above |
| an unspaced `\|`, a capital `X`, `Λ` | never: part of the name ("M\|O\|O\|N", "Lil Nas X") | |

A **library artist** is one with a release of its own on disk, in any
profile's library (`owned_sql('release_artist')`, the rule the Artists list
and the ghost heal use). Only a file makes it: not a row that only exists as
a credit, not an id on it (old splits left rows like "Penny" and "Sparrow",
and a match by name gave some of them ids), not a catalogue a fetch filed
under it, not a watch. Every automatic decision (the folder's first-listed rule, the release
repair) asks `collab_artist.library_has_artist`, which is that rule. Split
Artists only proposes from the library and splits what a provider list
confirms, so an identified row may raise its proposal.

A caller passes what it holds at the level it is: a provider's stored lists
as `evidence`, names its own context vouches for (the download's artist) as
`known`, library artists through `is_artist`, identified acts through
`is_act`. The catalogue's own track credits are library knowledge, never
vouched names: they may be what an old split left, and would prove the very
split they came from. A track's contributor list says who plays on the
track, never whose album it is ("Angus", "Julia Stone" on an Angus & Julia
Stone song).

## Existing migration boundary

This document defines the required architecture, not a claim that all older
jobs already comply. These still write tags on their own:

- Album Tag Consistency's split findings (#2072) for several albums of ONE
  artist: their files get the same album tags (the majority's), so a media
  server shows one album, while the library keeps several (two editions are
  not one release). A release split over several ARTISTS is no longer written
  this way: it is filed under its artist in the library first
  (`release_artist_repair.file_under`) and Re-tag writes the files
- Untagged Downloads: right for files outside the library (staging); a
  library file belongs to Re-tag
- the edition switch (`core/library2/edition_retag.py`, 3.7.2): reads the
  pinned release from its provider when the user switches (kept in memory
  for an hour, not in the catalogue), matches the songs to it itself and
  writes that pressing's ids, numbers, date, label and barcode with
  `write_tag_fields` after its own preview. The catalogue keeps the pin, not
  that read, so Re-tag would write the library's values, not the pressing's.
  The change is a fetcher that stores the pinned release's facts, then
  Re-tag writes them
- the user's own clicks on one album or track: Analyze ReplayGain
  (`core/library2/replaygain.py`) writes what it just measured under the file
  lock (a person's click passes an album lock anyway), but into a hand-tagged
  file too, and with an album gain of its own (the plain mean of the songs' LUFS; the loudness worker uses
  `loudness.album_loudness`, the length-weighted energy mean). Moving it to
  the worker's measurement and Re-tag changes that album gain. Fetch lyrics
  and Whisper (`core/library2/lyrics.py`) write `.lrc` sidecars and embed
  the lyrics

ReplayGain from the jobs has one writer now: the loudness worker and the
ReplayGain Filler measure and keep the result in `lib2_track_analysis`
(`loudness_worker.store_measurement`); Re-tag writes it
(`loudness_worker.write_through_retag`, `write_approved(['replaygain'])` for
an approved finding, over the file's own), under its file lock, album locks
and the hand-tagged guards. A file the library doesn't hold (a Filler
finding on a stray path) is still written directly.

A file changed outside SoulSync reaches the catalogue's view within a day:
Dead File Cleaner reads every file (`rescan_files`), the snapshot takes the
new tags and the tag check (`validate_tags`) files a Re-tag finding, which
closes by itself once the file agrees again. The tag check knows the nine
core fields (`EXPECTED_TAGS`) only: an id, ORIGINALDATE, ISRC or BPM changed
outside lands in the snapshot without a finding until Re-tag or MBID
Mismatch runs, and both are off by default. Giving the tag check Re-tag's
whole field list would file findings in every library at once (on one real
library 181 of 782 files carry an id that differs from the catalogue, 132 of
them Spotify track ids a relink changed), so it waits for a decision.

Path Mismatch is Reorganize's own finding and stays its writer. Track Number
Repair, Album Release Year, MBID Mismatch, Album Tag Consistency (one album)
and Compilation Origins heal the catalogue and hand the files to Re-tag and
Reorganize since the follow-up to #2372; Fix Unknown Artists, the BPM apply,
AcoustID mismatch "retag" and the release repair (#2142) since #2372. The map
of who calls whom is in [library-v2-job-map.md](library-v2-job-map.md).

The credit question ("whose credit is this, who leads it") has one kernel
module now: the first-listed chain (album list, the identified-whole guard,
the track's first artist, then `decide_credit`) is `release_lead`, and every
caller asks the library through one `credit_knowledge` (before, each built its
own lookups). Moving them changed no answer: the dev-vs-branch scan over 61k
real names, 149k built ones and 85k provider lists shows 0 differences. What
still answers the question its own way, each one a change of answers that
needs a decision, measured by the same scan:

- `release_lead`'s list steps read "a listed name, then a separator" with a
  grammar of their own (`_LISTED_SEPARATOR_RE`): a capital "X" cuts there
  ("Lil Nas X & Cardi B" with "Lil Nas" listed), " | ", "w/", "pres." and
  "meets" do not. The tokenizer in its place changes no answer on the 68k
  (credit, listed name) pairs providers gave; on built ones it keeps the
  capital X whole and cuts after "pres.", "meets" and " | " ("Boy Meets
  Girl" with only "Boy" listed). A listed name decided by `decide_credit`
  instead changes 222 real ones ("Ariana Grande & The Weeknd" would stay
  whole, `leads_a_band`)
- `core/library2/artist_merges._same_act`: "this artist with company" read
  by word prefix. The Artist Merge Review asks it; the release repair
  compares by `_same_name` only
- `core/library2/completeness._split_placeholder_credit` (#2420): Deezer's
  placeholder artist named after the whole line is cut at commas and " & "
  by its own regex, when the album's artist leads the line
- Two kernel rules that still pull against each other, which only data can
  settle: a known piece cuts an identified whole name ("Øneheart, Malek",
  e7923c21e, Split Artists), while an identified whole name stays whole
  against a known piece in `release_lead`'s guard ("Above & Beyond", #2131)

A change to any of these needs the large dev-vs-branch name scan, not only
the corpus: the corpus holds the cases someone reported, the scan finds the
ones nobody has yet.

## What a writer stores

- Everything it learns, including answers that change nothing ("this track is
  credited to one artist", "nothing found"), so a reader never makes it ask
  twice. `lib2_credit_checks` holds such answers with an age after which they
  are asked again.
- With its provenance: which provider, which id, when.
- Never over a user's value or a lock.

### Which field a provider may replace

Anybody may fill an empty field. Replacing a value has one owner, the refresh
(`native_enrich.refresh_native_entity_metadata`), and one rule per field:

| Field | Rule |
|---|---|
| any field of a song on disk | only from a match that is the recording on disk. One that is not writes nothing and is handed back; where that can't be told, empty fields only |
| title | another spelling, never another version |
| length | only an empty one. The song on disk is as long as it is |
| year, release date | the owner by the source order, never a later year once the album is out. An album pinned by hand has that release's |
| cover, genres | the cover order, the genre order |
| genres of an album an import decided (`genres_decided`, #3217) | only a source the settings name, and the files follow (`one_genre.follow`). Any provider, when all there was were the artist's genres |
| anything else | the first provider in the metadata order that knows it, once per refresh |
| a value somebody took back | not written again, by a source or from the file (`field_history.refused`) |

`tests/library2/test_catalogue_writers_ratchet.py` lists the modules that
replace a title, name, length, year, date or kind, each with its reason.

### The history of a field

Triggers on `lib2_artists`, `lib2_albums` and `lib2_tracks` write every change
of a descriptive field into `lib2_field_history`: old value, new value, when.
No writer has to remember it and none can go around it. The connection pool
puts the name on it before the commit: the job and its run, or the code that
wrote (`field_history.written_by`), the provider (`note_source`), the profile.

- `field_history.revert` takes back a run, single changes or a row, with a dry
  run. It leaves what has changed since. The rollback is a change like any
  other, so it can be taken back too.
- Ids and who-is-on-what are traced but not put back by it: a wrong match goes
  with `hand_back`, a merge or a move with its own undo.
- `field_history.adopt_backup` reads a database backup into it, for the time
  before the history.
- A thread pool that writes the catalogue starts its work through
  `field_history.carry`, or the changes lose their name.

## Checklist for a change (people and agents)

- [ ] Does the code read lib2, or does it call a provider? A catalogue reader that calls
      a provider directly must delegate to the fetching layer.
- [ ] Is there a kernel for this question? Use it; extend it if a case is
      missing, with a test.
- [ ] Does it store an id, or take one off? "Is this really it?" says who
      decides that. No name comparison, tolerance or "first hit" of its own.
- [ ] Is a missing piece of data fetched by a scoped writer, stored, and read
      again?
- [ ] Is a negative answer stored, so the next run doesn't ask again?
- [ ] Does the user's value (override, lock) still win?
- [ ] Does it fill an empty field, or replace a value? A replacement belongs in
      the refresh, under the field's rule.
- [ ] Does a healer commit catalogue changes before delegating file work?
- [ ] Does anything but Re-tag write a library file's tags, or anything but
      Reorganize move one? A job hands its files on (`follow.follow_approved`
      for an approved finding, `RepairWorker.request_projection` for a live
      run) and finds its cases in the catalogue and the stored tag snapshots,
      not by opening every file.
- [ ] Does it move files, or write tags into files that may just have moved? It
      asks `server_look` first, for all of them at once and before it takes a
      file's lock, and plans again after a wait.
- [ ] A new job: is it in every manifest of `core/repair_jobs/__init__.py`
      (data basis, effects, lock scope), with the effects it really has?
- [ ] Is the projection optional, scoped, lock-aware and retryable?
- [ ] Is the root cause fixed in its owning layer rather than patched per caller?
      Can the rule be said in one sentence that covers the unreported cases
      of the same kind too (no band-aid fixes, see "The rule")?
- [ ] Does every caller hand its data to the kernel at the level it is
      (provider list = evidence, own context = known, library rows = lookups)?
- [ ] Is a reported case added to that kernel's test corpus
      (`tests/matching/test_artist_credit_corpus.py` for credits)?
