# Library v2: who calls whom

A map of the jobs and passes that change the library, drawn after the rule in
[library-v2-data-flow.md](library-v2-data-flow.md): **fetchers** bring
evidence in, **healers** correct the catalogue, **projection writers** (Re-tag,
Reorganize) make the files match it. Each job does its own thing and asks the
owner of everything else.

It also shows where the code base stands: what follows the rule since the
artist-credit work (#2153) and #2372, what this change moves over (the jobs
that still wrote tags or moved files themselves, and the credit question's
last steps outside its kernel), and what is left.

## The map

| | Status | Meaning |
|---|---|---|
| ✅ | **done in #2153** | follows the rule since the artist-credit work |
| 🔷 | **#2372** | moved onto the rule in the first follow-up |
| 🟣 | **this PR** | moved onto the rule here: the jobs that still wrote tags or moved files |
| ⚙️ | **unchanged owner** | already did its own job right and is not changed here: the others now ask it (Re-tag writes tags, Reorganize moves files, `project_metadata` is the value the user sees) |

Every box names the PR that put it on the rule. A file changes by two roads
only, both owned by the projection writers, and what the job promised the
user picks the road:

- a heal that says "the library changes, the files follow" (Split Artists,
  the release repair) **asks** them: `request_projection`, and Re-tag /
  Reorganize act by their own settings. A heal at start, before the repair
  worker runs, puts the files in the follow-up queue instead, which the
  worker hands over as a findings-only run
- a finding or a job setting that says "this goes into the file" (apply a
  BPM, Fix Unknown Artists' "fix file tags" / "reorganize files", a track
  number, a release year, a wrong MusicBrainz id, an album's tags) **hands
  them exactly that change**: `follow.follow_approved`, which is
  `retag.write_approved` plus the Reorganize queue. The file changes now,
  through their rules (hand-tagged files, locks, the library path resolver),
  never a codec of the job's own

```mermaid
flowchart LR
    classDef done fill:#1b7a3a,stroke:#0d4d22,stroke-width:2px,color:#ffffff
    classDef prev fill:#1d5fd1,stroke:#0b3a8f,stroke-width:2px,color:#ffffff
    classDef thispr fill:#7048e8,stroke:#4c2bb5,stroke-width:3px,color:#ffffff
    classDef todo fill:#e8590c,stroke:#a33a00,stroke-width:2px,color:#ffffff,stroke-dasharray:6 4
    classDef owner fill:#495057,stroke:#212529,stroke-width:2px,color:#ffffff

    subgraph LEGEND["Legend"]
        direction TB
        L1["✅ done · #2153"]:::done
        L2["🔷 #2372"]:::prev
        L3["🟣 this PR"]:::thispr
        L5["⚙️ unchanged owner<br/>the others ask it"]:::owner
    end

    subgraph F["1 · Fetchers a healer asks (answers stored)"]
        CF["✅ Credit fetcher · #2153<br/>ensure_track_credits"]:::done
        TS["🔷 Tag snapshot fetcher · #2372<br/>fetch_tag_snapshot"]:::prev
        SS["🟣 stored_snapshot<br/>read once when never read<br/>or before it kept the ids"]:::thispr
        MBR["🟣 MusicBrainz recording check<br/>mb_recordings"]:::thispr
        MBY["🟣 Original-date fetcher<br/>original_dates · mb_reconcile<br/>(stored, into the catalogue)"]:::thispr
        TL["⚙️ Tracklist fetcher<br/>resolve_tracklist"]:::owner
        MBC["🟣 MusicBrainz compilation plan<br/>a provider snapshot per album"]:::thispr
    end

    subgraph K["Kernels: one question, one function"]
        DC["✅ decide_credit · #2153"]:::done
        RL["🟣 release_lead<br/>the first-listed chain"]:::thispr
        CK["🟣 credit_knowledge<br/>act · artist · name"]:::thispr
        NK["🔷 artist_name_key · #2372"]:::prev
        SD["🟣 retag.stored_differences<br/>does a file differ from the library?"]:::thispr
        RN["🟣 release_numbering<br/>where does the release place a track?"]:::thispr
        PM["⚙️ project_metadata"]:::owner
        BP["⚙️ build_final_path_for_track"]:::owner
        UFT["⚙️ tags_to_library.apply<br/>a track onto another album"]:::owner
    end

    subgraph H["2 · Healers: change the catalogue only"]
        SA["✅ Split Artists · #2153"]:::done
        RR["🔷 Release repair · Fix Unknown Artists ·<br/>BPM apply · AcoustID retag · #2372"]:::prev
        TNR["🟣 Track Number Repair<br/>the library's numbering"]:::thispr
        ARY["🟣 Album Release Year<br/>files behind the original date"]:::thispr
        MBID["🟣 MBID Mismatch<br/>the library's MusicBrainz ids"]:::thispr
        ATC["🟣 Album Tag Consistency<br/>files vs library (one album)"]:::thispr
        CO["🟣 Compilation Origins<br/>songs to their original albums"]:::thispr
    end


    subgraph P["3 · Projection writers: the only ones that touch files"]
        RT["⚙️ Library Re-tag<br/>write_approved (clear=) ·<br/>ORIGINALDATE · 🟣"]:::owner
        RO["⚙️ Library Reorganize"]:::owner
    end

    SA --> CF & DC
    RL --> DC
    RL & DC -.-> CK
    RR --> TS & NK
    TNR --> RN
    RN --> TL
    TNR & ARY & ATC --> SS
    MBID --> MBR
    MBID & ATC --> SD
    ARY --> MBY
    ARY --> SD
    SA -- "request_projection" --> RT & RO
    RR -- "write_approved · queue" --> RT & RO
    TNR & ARY & ATC -- "follow_approved:<br/>tags + Reorganize queue" --> RT & RO
    MBID -- "write_approved" --> RT
    CO -- "move: Use File Tags' kernel,<br/>the reviewed values" --> UFT
    CO --> MBC
    CO -- "follow_approved" --> RT & RO
    RT --> PM
    RO --> BP
```

Every box carries its status twice, as a colour and as a symbol, so it reads
the same in light and dark mode. Fetchers that run on their own (the
enrichment workers, the library scan, the server sync) are left out: they
store evidence and nothing in this map changes them. Nobody but Re-tag and
Reorganize moves a library file now. Album Tag Consistency's split findings
(#2072), the edition switch and the user's own Analyze ReplayGain click still
write tags themselves (see "Left, files").

## One heal, start to finish

A compilation the old wishlist add split over its performers: every file says
album artist "Various Artists", the catalogue filed track 11 under Mark
Whites.

```mermaid
sequenceDiagram
    autonumber
    participant Start as Start (bootstrap)
    participant RR as Release repair
    participant TS as Tag snapshot fetcher
    participant DB as Catalogue (lib2_*)
    participant LK as Lock (#2046)
    participant RT as Re-tag / Reorganize

    Start->>RR: after the import: once per version, then changed albums
    RR->>DB: albums whose files' stored album artist names someone else
    opt a file was never read
        RR->>TS: fetch_tag_snapshot(file)
        TS->>DB: snapshot stored (every later reader has it)
    end
    RR->>LK: is the album locked?
    alt not locked
        RR->>DB: release back under Various Artists, performer keeps the track credit
        RR->>DB: moved files into the follow-up queue
        Note over DB,RT: the repair worker starts later and, when idle,
        DB->>RT: hands them over as a findings-only run
        RT->>RT: a file that now says something else is a finding to apply
    else locked by the user ("i reviewed this")
        RR->>LK: locks.blocks: nothing moves
        LK->>LK: remembered, the album page shows what the lock kept away
    end
```

Before this change Re-tag carried its own rule for the case
(`keeps_various_artists`): it decided the file was right and the catalogue
wrong, kept "Various Artists" in the file, and the tag check reported
"differs" forever. The catalogue stayed wrong for every other reader (the
artist page, the folder planner, the stats). Now the catalogue is put right
once and every reader, Re-tag included, agrees with it.

The same circle existed once more. Album Tag Consistency found the files of
one release under several album artists and wrote its guess ("Various
Artists") into the files; the library still said the performer, so Re-tag
wrote the performer back and the finding returned. The rule now: **whose
release it is gets answered in the library, by the release's own provider or a
person, and the files only ever follow.** The import asks the same kernel
before it makes an album row (`release_credit.album_of_release`), so a song
from a soundtrack no longer opens a second album under its singer.

| Who | Part |
|---|---|
| Import, wishlist add | one row per provider release, whoever leads the song |
| Release repair | puts existing rows right: the provider's word, then the files' |
| Album Tag Consistency | reports files that disagree; its guess is a suggestion for a person |
| Duplicate Detector | joins rows its provider lists as the same recordings |
| Re-tag | writes the album artist a source vouches for over anything, else keeps a real name (#800); with "fill missing" the difference is a finding |
| Reorganize | moves the files to where the library files the release |
| Use File Tags | the other direction, with Re-tag's own idea of a difference |
| One Genre per Album | neither direction: decides the genre again by the import's rules (`core/metadata/one_genre.py`) and, once approved, writes it into the album and its files |

## 🔒 The lock: one gate for every automated change

A lock (#2046, the lock on an album or artist page) is "I reviewed this,
hands off". It has six scopes: tags, artwork, metadata, files, match,
upgrades. **A person is never blocked**: what you do on the page itself
always works. Every automated change asks the lock kernel
(`core/library2/locks.py`), at one of these gates:

```mermaid
flowchart LR
    classDef done fill:#1b7a3a,stroke:#0d4d22,stroke-width:2px,color:#ffffff
    classDef thispr fill:#1d5fd1,stroke:#0b3a8f,stroke-width:3px,color:#ffffff
    classDef owner fill:#495057,stroke:#212529,stroke-width:2px,color:#ffffff
    classDef lock fill:#862e9c,stroke:#5f1f70,stroke-width:3px,color:#ffffff

    LK["🔒 Lock kernel<br/>locks.blocks · lock_map<br/>6 scopes per album / artist"]:::lock

    subgraph G1["Gate 1 · every repair job"]
        JS["⚙️ JOB_LOCK_SCOPE<br/>each job must say what a lock<br/>means to it, or the app won't start"]:::owner
        FG["⚙️ the worker files no finding and<br/>runs no bulk fix on a locked album"]:::owner
        SUB["⚙️ file scans skip locked albums<br/>(drop_locked_subjects)"]:::owner
    end

    subgraph G2["Gate 2 · the projection writers"]
        RT["⚙️ Re-tag: tags, artwork"]:::owner
        RO["⚙️ Reorganize: files"]:::owner
        UP["⚙️ cover apply · tag fill ·<br/>lyrics · quality upgrades"]:::owner
    end

    subgraph G3["Gate 3 · catalogue heals outside a job"]
        DR["⚙️ duplicate repair · release split ·<br/>enrichment · provider writes"]:::owner
        RR["🔷 release repair · #2372<br/>own SQL → the kernel"]:::thispr
        CC["🔷 compilation credit · #2372<br/>did not ask before"]:::thispr
        VG["🔷 Various Artists id heal · #2372<br/>did not ask before"]:::thispr
        RK["🔷 release kind · #2372<br/>own SQL → lock_map"]:::thispr
    end

    G1 --> LK
    G2 --> LK
    G3 --> LK
    LK -- "kept away: remembered,<br/>the album page shows it" --> PAGE["album page"]:::owner
```

Gates 1 and 2 catch most of it: a job can't be added without saying what a
lock means to it, and every file write goes through Re-tag or Reorganize. A
heal that runs outside a job (at start, inside a fetcher) has to ask itself:
that is where #2372 found the three that didn't, or did with their own
SQL. A fetcher storing evidence (a tag snapshot, a credit list) changes
nothing a person reviewed, so it records and the heal that would use it
asks.

🟣 This PR: Track Number Repair and MBID Mismatch change the library now, so
their lock scope (`JOB_LOCK_SCOPE`) is `metadata`;
Compilation Origins moves songs between albums, so its scope is `match`.
Their file writes pass Gate 2 like every other.

## Job by job

| Job / pass | Before | Now | Since |
|---|---|---|---|
| Split Artists | split names itself, wrote tags | heals the catalogue (`heal_combined_artist`), asks Re-tag / Reorganize | ✅ #2153 |
| Reconcile, local credit pass, collab ghosts, after a download | each split on its own rule | hand list-like names to Split Artists (`request_split`) | ✅ #2153 |
| Credit fetcher | provider lookups inside each job | one scoped fetcher, answers stored (`lib2_credit_checks`) | ✅ #2153 |
| Release repair (#2142 / #2240) | once per marker (`_v2`, `_v3`, a new marker per case), read files itself, its own SQL for locks | one full pass per version, then on each start, and between the repair worker's jobs while the server runs, only the albums whose files changed since the last pass, from stored snapshots; a credit line nothing proves a list gets no artist of its own; never-read files through the snapshot fetcher, VA spellings one artist, the moved files queued for a findings-only Re-tag / Reorganize run, locks through the lock kernel (the album page shows what was kept) | 🔷 #2372 |
| Re-tag and the tag check | own exception for compilations (`keeps_various_artists`) | project the catalogue, no case of their own | 🔷 #2372 |
| Artist Merge Review | read every file's tags for "merged by mistake" | reads stored snapshots (fetcher for never-read files) | 🔷 #2372 |
| Compilation credit (A05), Various Artists id heal (#2229), release kind | changed a locked album's credits without asking; release kind read the lock table with its own SQL | ask the lock kernel (`locks.blocks`, `lock_map`) | 🔷 #2372 |
| Fix Unknown Artists | fixed the catalogue, then wrote the tags with its own field set | fixes the catalogue; "fix file tags" goes through `retag.write_approved`, "reorganize files" through the Reorganize queue, as before | 🔷 #2372 |
| "Same artist name?" (importer, credit kernel, scanner, merges, VA guard, import naming, 9 lookups) | seven keys: `LOWER(name)`, `COLLATE NOCASE`, copies without the #2321 fold, a dash-only fold | one key (`artist_name_key`, the catalogue's `name_key`) and one lookup (`artist_ids_named`) | 🔷 #2372 |
| "Same credit, spelling aside?" (Re-tag, Artist Merge Review) | two functions, one transliterated (王菲 equalled 王非) | one (`credit_name_key`), built on the name key | 🔷 #2372 |
| "A Various Artists credit?" (path planner, VA guard, repair worker) | hand-written lists | `is_various_artists_name` | 🔷 #2372 |
| BPM apply (Metadata Gap) | wrote the bpm with the repair worker's own codec | catalogue first, then `retag.write_approved(['bpm'])`: the file still changes on approve | 🔷 #2372 |
| Metadata Gap Filler | took the first hit of its own MusicBrainz search, and the isrc of any stored match; applying replaced an id that had come since | asks the worker's match (`musicbrainz_worker.match_song`), takes an isrc only from a match that is the song (`Ours.refuses`), fills empty fields only, and closes an open proposal that no longer holds | after #2372 |
| AcoustID mismatch "retag" | re-homed the file in the catalogue, then wrote title and artist with its own field set | the same re-home, then `retag.write_approved(['title', 'artist', 'artists'])`: never album artist (#1289) | 🔷 #2372 |
| Track Number Repair | read every file's number, wrote the number tags with its own codec and renamed the file; after a download it walked the album folders with its own provider cascade | heals the library's numbering from the owning edition or a stored complete tracklist (a hand-set number wins); the files follow through `follow_approved` (number tags, Reorganize names the file); a download batch asks for a scoped run | 🟣 this PR |
| Album Release Year | asked MusicBrainz about every album on every run, wrote ORIGINALDATE / DATE with its own codec, set the album's year, renamed the album folder itself | the original release date is a catalogue fact (`original_release_date`, new, album and song #2053) the fetchers store (`original_dates`, asked once and kept; `mb_reconcile` when it matches the group). The job asks the fetcher for albums missing it and reports the files behind; Re-tag writes ORIGINALDATE / ORIGINALYEAR. It sets no year and moves no folder | 🟣 this PR |
| MBID Mismatch | read every file's ids, asked MusicBrainz about every embedded id on every run, stripped / rewrote tags with its own codec | checks the library's recording id once (`mb_recordings`, stored); a wrong id is cleared in the library, Re-tag takes it out of the files (`write_approved(clear=...)`); an album's files with another release id get the library's | 🟣 this PR |
| Album Tag Consistency (one album) | opened every file, took the majority as the truth and wrote it with its own codec | reads the stored snapshots; the library is the reference (`stored_differences`), applying hands those tags to Re-tag | 🟣 this PR |
| Album Tag Consistency (a release split over several albums, #2072) | writes the majority's album tags into all their files so a media server shows one album; the library keeps several | split over several artists: filed under the release's artist in the library, the files follow through Re-tag. Several albums of one artist: unchanged | 🔷 / 🚧 to do |
| Loudness worker, ReplayGain Filler (#2408) | the worker wrote the ReplayGain it measured with its own call, past album locks (#2046); the Filler's fix wrote into any file its finding named, a hand-tagged one too, outside the file lock Reorganize's mover holds (a bulk run already left locked albums alone) | both measure and keep (`store_measurement`); Re-tag writes it (`write_through_retag`; the Filler's approved finding with `write_approved(['replaygain'])`, over the file's own), under its file lock, album locks and the hand-tagged guards | 🟣 this PR |
| Compilation Origins | asked MusicBrainz about every compilation every run; wrote the original album into the song's tags with its own call, then the library followed the file | the answer is a stored provider snapshot; the library moves first (Use File Tags' move, handed the reviewed values: the original album under the same artist), then Re-tag writes album, date, numbers and release id, Reorganize files it | 🟣 this PR |

## Why this is the better architecture

- **One answer per question.** alt‐J (musicbrainz's hyphen) and alt-J were one
  artist in the catalogue since #2321, but two in the credit kernel, the
  scanner and every `LOWER(name)` lookup. Every copy of a rule is a place the
  next fix forgets. With one key the fix for #2321 reaches every reader.
- **The catalogue is right, not just the file.** A projection exception
  (`keeps_various_artists`) hides the symptom in one writer and leaves the
  catalogue wrong for every other reader. A healer fixes it where it is wrong.
- **No marker per bug.** The release repair needed a new once-marker for
  every case that turned up after its last run. Running as a healer on the
  stored evidence it finds new cases by itself and costs nothing on a settled
  library.
- **The user's settings decide what happens to files.** A healer that writes
  tags or queues moves on its own bypasses Re-tag's and Reorganize's switches,
  dry run, hand-tagged protection and locks. Asking them keeps every file
  change behind the same settings.
- **Detection stays put once healed.** A job that detects from files but heals
  the catalogue reports the same subject again until a projection ran. Reading
  the catalogue (stored snapshots), the subject is gone once the heal commits.
- **Each job is small and testable.** A healer is tested on catalogue rows; the
  tag codec and the file mover are tested once, in their owners.

## Why the questions moved into kernels

A kernel is the one function that answers one question ("are these the same
artist name?", "is this album locked?", "is this a Various Artists
credit?"). Every caller asks it and passes in what it knows, nobody copies
the rule. #2372 moved four questions into one function each, and each
copy that went had already drifted:

| Question | Before | What the copies got wrong |
|---|---|---|
| same artist name? | 7 copies: the catalogue key, the credit kernel's key, the scanner's dash fold, the import naming, the VA guard, 9 `LOWER(name)` lookups | #2321 fixed alt‐J / alt-J in the catalogue only. The credit kernel, the scanner and every lookup still saw two artists, and `_identified_name_keys` put both kinds of key in one set, so an identified artist could go unrecognised |
| same credit, spelling aside? | 2 copies: Re-tag's and Artist Merge Review's | one transliterated with unidecode (王菲 and 王非 became one credit), the other did not |
| a Various Artists credit? | hand lists in the path planner, the VA guard, the repair worker | each list knew other spellings: the repair worker's had no "VA" or "V.A.", the path planner's no "Various Artist" or "Diverse Interpreten" |
| is this album locked? | own SQL in the release repair and release kind, no question at all in two heals | a locked album got new credits behind the user's back |
| who leads this release credit? (this PR) | the first-listed chain in `collab_artist`, beside the kernel | nothing yet: moved as it was, the credit scan shows 0 changed answers. It is where the next fix lands once (`release_lead`) |
| what does the library know about this name? (this PR) | a lookup lambda per caller (8 callers) | a caller could hand the kernel "has an id" where it meant "has a release on disk"; now `credit_knowledge` |

What one kernel buys:

- **A fix reaches every caller.** The next spelling #2321 missed goes into
  `fold_marks` once, and the catalogue, the credit decisions, the scanner and
  every lookup know it. Stored keys are re-keyed once, by version.
- **One test corpus.** A reported name is a row in one test file, not a test
  per caller that each tests its own copy.
- **Callers stay small.** A job asks and acts. It doesn't carry its own
  version of a rule that a reviewer has to compare with the others.

## The whole system, as it works today

Everything that reads or writes the library, after this branch. Solid arrows
write the catalogue, thick arrows write or move a **file**, dotted arrows
only read.

```mermaid
flowchart LR
    classDef src fill:#ffffff,stroke:#868e96,stroke-width:2px,color:#212529
    classDef fetch fill:#0b7285,stroke:#08525e,stroke-width:2px,color:#ffffff
    classDef db fill:#862e9c,stroke:#5f1f70,stroke-width:3px,color:#ffffff
    classDef heal fill:#1d5fd1,stroke:#0b3a8f,stroke-width:2px,color:#ffffff
    classDef owner fill:#495057,stroke:#212529,stroke-width:2px,color:#ffffff
    classDef todo fill:#e8590c,stroke:#a33a00,stroke-width:2px,color:#ffffff,stroke-dasharray:6 4
    classDef files fill:#2b8a3e,stroke:#1b5e27,stroke-width:3px,color:#ffffff

    subgraph S["Outside sources"]
        PROV["Providers<br/>Spotify · Deezer · MusicBrainz ·<br/>Tidal · Discogs · iTunes · …"]:::src
        DL["Downloads<br/>Soulseek · torrents · usenet · …"]:::src
        SRV["Media servers<br/>Plex · Jellyfin · Navidrome"]:::src
        DISKIN[("Music files on disk<br/>(read)")]:::files
    end

    subgraph IN["1 · Fetchers: evidence into the catalogue"]
        ENR["Enrichment workers<br/>ids · images · genres ·<br/>artist lists of matched tracks"]:::fetch
        CF["Credit fetcher<br/>one track's artist list,<br/>when a healer asks"]:::fetch
        IMP["Import pipeline<br/>tags and places a NEW file,<br/>links it into the catalogue"]:::fetch
        SCAN["Library scan · folder watch"]:::fetch
        MSS["Media server sync"]:::fetch
        TS["Tag snapshot fetcher<br/>what a file's tags say"]:::fetch
    end

    DB[("Catalogue · lib2_*<br/>the truth: artists, releases,<br/>tracks, files, ids, credits,<br/>the user's own values, locks")]:::db

    subgraph HL["2 · Healers: catalogue only"]
        HE["Split Artists · release repair ·<br/>duplicate repair · Artist Merge Review ·<br/>Fix Unknown Artists · BPM apply ·<br/>AcoustID retag · Track Number ·<br/>Release Year · MBID · Tag Consistency · …"]:::heal
    end

    subgraph OUT["3 · Projection writers"]
        RT["Library Re-tag<br/>the file's tags"]:::owner
        RO["Library Reorganize<br/>the file's name and folder"]:::owner
    end


    FILES[("Music files on disk<br/>(written)")]:::files
    UI["Library pages · player · stats<br/>(read through project_metadata)"]:::src

    PROV -.-> ENR
    PROV -.-> CF
    DL ==>|"new file"| IMP
    SRV -.-> MSS
    DISKIN -.-> SCAN
    DISKIN -.-> TS

    ENR --> DB
    CF --> DB
    IMP --> DB
    SCAN --> DB
    MSS --> DB
    TS --> DB
    IMP ==>|"tags, places"| FILES

    DB -.-> HE
    HE --> DB
    HE -->|"request_projection ·<br/>write_approved"| OUT
    DB -.-> OUT
    RT ==>|"tags"| FILES
    RO ==>|"moves"| FILES

    DB -.-> UI
```

Read it from left to right: evidence comes in (1), the catalogue is
corrected (2), the files follow the catalogue (3). The healers ask
MusicBrainz through stored answers too now (the recording check, the release
year), so a second run asks nobody. The music files show
twice, as a source the scan reads and as what the writers write. The import is the one
writer of a file that isn't in the library yet. Inside the library only
Re-tag and Reorganize touch a file, apart from the #2072 split findings' tag write.
Every arrow into the catalogue or onto a file passes the lock gates above.

## What this PR moved, and what is left

The five jobs that still wrote tags or moved files mostly detected from the
files too, so each moved in three steps: detection to the catalogue (stored
snapshots, stored answers), the heal into the catalogue, and the file change
to the owners by the road the finding promises.

```mermaid
flowchart LR
    classDef step fill:#7048e8,stroke:#4c2bb5,color:#ffffff
    A["detects from the catalogue<br/>(stored snapshots, stored answers)"]:::step --> B["heals the catalogue, commits"]:::step
    B --> C["follow_approved:<br/>Re-tag's writer + Reorganize queue"]:::step
```

What changes for users, job by job:

- **Track Number Repair** fixes the library's numbers, and the file's tag
  and name follow (the file name after your folder template now, through
  Reorganize; its Reorganize files setting turns that off). A file whose
  number is behind a library that is already right is the same finding.
- **Album Release Year** puts the original release date into the files'
  ORIGINALDATE / ORIGINALYEAR tags. The date is stored by the fetchers and
  kept (asked again after 180 days, 14 when nothing was found). The job no
  longer changes the album's year or renames its folder: which date an album
  shows is the library's question, not this job's.
- **MBID Mismatch** asks MusicBrainz once per track and id. Its fix also
  clears the id in the library, and the album pass writes the library's
  release id, not the majority's (an album the library has no MusicBrainz
  release for is left alone).
- **Album Tag Consistency** writes the library's album, album artist and
  release id into one album's files, not the majority's. A release split over
  several artists is filed under its own artist in the library; only the
  split over several albums of one artist (#2072) works as before.

- **Compilation Origins** (#2077) moves the songs in the library first, onto
  their original albums under the same artist (it only handles an artist's
  own compilation), with Use File Tags' move handed the reviewed values, and
  the files follow through Re-tag and Reorganize. Its MusicBrainz answer is
  stored, so a monthly run does not look every song up again.

Left, files: Album Tag Consistency's split findings (#2072) still write the
majority's album tags into the files of a release the library holds as
several albums of one artist, so a media server shows one album. Re-tag cannot do that
while the library says several albums; the change is to settle which
release they are in the library (merging is not it: the two Major Lazer
"Extended" albums on the dev data are two editions with different
tracklists, and a merge made one album of 24 tracks). Untagged Downloads
writes tags into files outside the library (staging), which is right.
The edition switch (3.7.2) writes the pinned release into the files with its
own field set (`edition_retag`): the pressing's label, barcode and numbering
are read from the provider when the user switches and kept in memory, not in
the catalogue, so Re-tag has nothing to write them from until a fetcher
stores them. The user's own Analyze
ReplayGain click on an album or track still writes what it measured itself,
into a hand-tagged file too, with its own album gain (data-flow doc). The loudness
worker and the ReplayGain Filler measure and keep; Re-tag writes the
ReplayGain (`write_through_retag`).
| Library Re-tag, depth "full" | asked every provider by the stored ids, the last one to answer won: the artist's own remix or a later upload gave songs and albums its title, length and year | the refresh's rules (data-flow doc, "Which field a provider may replace"); its run is in the metadata history and can be taken back | metadata integrity |
| Metadata Check | did not exist | reads the catalogue, the stored file tags and the history; reports matches that are another recording, titles and dates another release left, and runs that rewrote a large part of the library. A fix heals the catalogue and asks Re-tag / Reorganize | metadata integrity |
| An artist's id in the enrichment workers | the first hit with the name; then every matched song wrote its own artist id over it, the last one won | one way for all of them and the Enrich button (`artist_page_search.settle`): the page most of the artist's releases speak for. A song is a vote | metadata integrity |
| Albums and songs of AudioDB, Discogs, JioSaavn and Genius | the name, each with its own comparison | the check the other sources have (`ours`): isrc, length, version, whose it is | metadata integrity |

Left, credits: the list steps' own separator grammar, the Artist Merge
Review's `_same_act`, #2420's placeholder split and the Øneheart / Above &
Beyond pull (data-flow doc, "Existing migration boundary"). Each changes
answers, so each waits for a decision with the credit scan's numbers.

### Metadata Check

Run **Metadata Check** from the Tools job list under **Tags & metadata**. It
asks no provider and opens no file: what a source says about a match is its
stored answer, or the one in the cache of its searches. Three kinds of findings:

- **Another Recording**: a song matched to a remix, live take or instrumental
  of itself. The fix takes the match off and puts title and length back.
- **Another Release's Facts**: an album whose title became another edition's
  or whose year moved later. The fix puts back what the history has.
- **Mass Change**: one run that replaced a hundred or more titles, lengths and
  dates. The fix takes all of them back. It never runs by itself.

An artist who may be matched to a namesake's page is no finding: the library
can't tell by itself. When nothing speaks for the page, or our songs name
another one, the artist goes back to that source's worker, which compares what
is on the pages and corrects the match (data-flow doc, "Is this really it?").
At most 500 artists wait at a source at once because of this, 100 at Spotify,
the ones a song speaks against first. A big library gets through over some days
and new music is still looked up in between.

For the time before the history was kept, read a database backup in first:
`POST /api/library/v2/metadata-history/adopt-backup {"filename": "..."}` with
a name from the backup list. It changes no metadata.

`GET /api/library/v2/metadata-history` lists the runs, with `run_id` or
`entity_type` and `entity_id` the changes. `POST .../metadata-history/revert`
takes a run, changes or a row back (`dry_run` is the default). A song's and an
album's history shows the changes with an Undo.

### Misfiled Song Repair

Run **Misfiled Song Repair** from the Tools job list under **Tags & metadata**.
It checks the shared library for stored MusicBrainz release tags that point to
another release with a unique empty slot for the same recording. Suggestions
appear in **Findings**. Choose **Move Song** on a finding to preview the move
and confirm it. The scan itself only queues findings.
