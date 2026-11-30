# Library v2: who calls whom

A map of the jobs and passes that change the library, drawn after the rule in
[library-v2-data-flow.md](library-v2-data-flow.md): **fetchers** bring
evidence in, **healers** correct the catalogue, **projection writers** (Re-tag,
Reorganize) make the files match it. Each job does its own thing and asks the
owner of everything else.

It also shows where the code base stands: what follows the rule since the
artist-credit work (#2153), what this change moves over, and what is still
to come.

## The map

| | Status | Meaning |
|---|---|---|
| ✅ | **done in #2153** | follows the rule since the artist-credit work |
| 🔷 | **this PR (#NEW)** | moved onto the rule here |
| 🚧 | **still to do** | still writes or moves files itself, next steps below |
| ⚙️ | **owner** | was always the owner: a kernel or a projection writer |

Every box names the PR that put it on the rule. A file changes by two roads
only, both owned by the projection writers, and what the job promised the
user picks the road:

- a heal that says "the library changes, the files follow" (Split Artists,
  the release repair) **asks** them: `request_projection`, and Re-tag /
  Reorganize act by their own settings. A heal at start, before the repair
  worker runs, puts the files in the follow-up queue instead, which the
  worker hands over as a findings-only run
- a finding or a job setting that says "this goes into the file" (apply a
  BPM, Fix Unknown Artists' "fix file tags" / "reorganize files") **hands
  them exactly that change**: `retag.write_approved`, the Reorganize queue.
  The file changes now, through their rules (hand-tagged files, locks, the
  library path resolver), never a codec of the job's own

```mermaid
flowchart LR
    classDef done fill:#1b7a3a,stroke:#0d4d22,stroke-width:2px,color:#ffffff
    classDef thispr fill:#1d5fd1,stroke:#0b3a8f,stroke-width:3px,color:#ffffff
    classDef todo fill:#e8590c,stroke:#a33a00,stroke-width:2px,color:#ffffff,stroke-dasharray:6 4
    classDef owner fill:#495057,stroke:#212529,stroke-width:2px,color:#ffffff

    subgraph LEGEND["Legend"]
        direction TB
        L1["✅ done · #2153"]:::done
        L2["🔷 this PR · #NEW"]:::thispr
        L3["🚧 still to do"]:::todo
        L4["⚙️ owner, always was"]:::owner
    end

    subgraph F["1 · Fetchers: evidence in, stored"]
        KM["✅ Enrichment workers · #2153<br/>Tidal · MusicBrainz · JioSaavn store the<br/>artist list of every track they match<br/>(keep_match_credits, nobody calls them)"]:::done
        CF["✅ Credit fetcher · #2153<br/>asks for what is still missing<br/>(ensure_track_credits)"]:::done
        TS["🔷 Tag snapshot fetcher · #NEW<br/>reads a never-read file once<br/>(fetch_tag_snapshot)"]:::thispr
        OF["⚙️ The other fetchers<br/>library scan · media server sync ·<br/>enrichment sweep · lyrics · covers · BPM"]:::owner
    end

    subgraph K["Kernels: one question, one function"]
        DC["✅ decide_credit · #2153<br/>one act or several?"]:::done
        NK["🔷 artist_name_key · artist_ids_named · #NEW<br/>same artist name? who goes by it?"]:::thispr
        VA["🔷 is_various_artists_name · #NEW<br/>a compilation credit?"]:::thispr
        PM["⚙️ project_metadata<br/>the value the user sees"]:::owner
        BP["⚙️ build_final_path_for_track<br/>where a file belongs"]:::owner
    end

    subgraph H["2 · Healers: change the catalogue only"]
        SA["✅ Split Artists · #2153<br/>the one job that splits"]:::done
        RC["✅ Reconcile · credit pass · ghosts ·<br/>after a download · #2153"]:::done
        RR["🔷 Release repair · #NEW<br/>(#2142 / #2240) every start, not once"]:::thispr
        AMR["🔷 Artist Merge Review · #NEW<br/>reads stored snapshots"]:::thispr
        UAR["🔷 Fix Unknown Artists · #NEW"]:::thispr
        BPM["🔷 BPM apply · #NEW<br/>(Metadata Gap)"]:::thispr
        ACR["🔷 AcoustID 'retag' · #NEW"]:::thispr
    end

    subgraph T["🚧 Still write or move files themselves"]
        MBID["🚧 Album MBID mismatch"]:::todo
        ATC["🚧 Album Tag Consistency"]:::todo
        TNR["🚧 Track Number Repair"]:::todo
        ARY["🚧 Album Release Year"]:::todo
    end

    subgraph P["3 · Projection writers: the only ones that touch files"]
        RT["⚙️ Library Re-tag<br/>write_approved · #NEW"]:::owner
        RO["⚙️ Library Reorganize"]:::owner
    end

    RC -- "request_split" --> SA
    SA -- "asks, scoped" --> CF
    SA --> DC
    RR -- "never-read file" --> TS
    AMR -- "never-read file" --> TS
    RR --> VA
    RR --> NK
    KM -. "stored lists" .-> CF
    SA -- "request_projection" --> RT & RO
    RR -- "at start: follow-up queue" --> RT & RO
    UAR -- "Fix file tags: write_approved" --> RT
    UAR -- "Reorganize files: queue" --> RO
    BPM & ACR -- "approved: write_approved" --> RT
    T -. "next" .-> RT & RO
    RT --> PM
    RO --> BP
```

Every box carries its status twice, as a colour and as a symbol, so it reads
the same in light and dark mode. Once the 🚧 box is empty, nobody but Re-tag
and Reorganize writes a tag or moves a library file.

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

    Start->>RR: every start, after the import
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
        RR["🔷 release repair · #NEW<br/>own SQL → the kernel"]:::thispr
        CC["🔷 compilation credit · #NEW<br/>did not ask before"]:::thispr
        VG["🔷 Various Artists id heal · #NEW<br/>did not ask before"]:::thispr
        RK["🔷 release kind · #NEW<br/>own SQL → lock_map"]:::thispr
    end

    G1 --> LK
    G2 --> LK
    G3 --> LK
    LK -- "kept away: remembered,<br/>the album page shows it" --> PAGE["album page"]:::owner
```

Gates 1 and 2 catch most of it: a job can't be added without saying what a
lock means to it, and every file write goes through Re-tag or Reorganize. A
heal that runs outside a job (at start, inside a fetcher) has to ask itself:
that is where this PR found the three that didn't, or did with their own
SQL. A fetcher storing evidence (a tag snapshot, a credit list) changes
nothing a person reviewed, so it records and the heal that would use it
asks.

## Job by job

| Job / pass | Before | Now | Since |
|---|---|---|---|
| Split Artists | split names itself, wrote tags | heals the catalogue (`heal_combined_artist`), asks Re-tag / Reorganize | ✅ #2153 |
| Reconcile, local credit pass, collab ghosts, after a download | each split on its own rule | hand list-like names to Split Artists (`request_split`) | ✅ #2153 |
| Credit fetcher | provider lookups inside each job | one scoped fetcher, answers stored (`lib2_credit_checks`) | ✅ #2153 |
| Release repair (#2142 / #2240) | once per marker (`_v2`, `_v3`, a new marker per case), read files itself, its own SQL for locks | every start from stored snapshots, never-read files through the snapshot fetcher, VA spellings one artist, the moved files queued for a findings-only Re-tag / Reorganize run, locks through the lock kernel (the album page shows what was kept) | 🔷 this PR (#NEW) |
| Re-tag and the tag check | own exception for compilations (`keeps_various_artists`) | project the catalogue, no case of their own | 🔷 this PR (#NEW) |
| Artist Merge Review | read every file's tags for "merged by mistake" | reads stored snapshots (fetcher for never-read files) | 🔷 this PR (#NEW) |
| Compilation credit (A05), Various Artists id heal (#2229), release kind | changed a locked album's credits without asking; release kind read the lock table with its own SQL | ask the lock kernel (`locks.blocks`, `lock_map`) | 🔷 this PR (#NEW) |
| Fix Unknown Artists | fixed the catalogue, then wrote the tags with its own field set | fixes the catalogue; "fix file tags" goes through `retag.write_approved`, "reorganize files" through the Reorganize queue, as before | 🔷 this PR (#NEW) |
| "Same artist name?" (importer, credit kernel, scanner, merges, VA guard, import naming, 9 lookups) | seven keys: `LOWER(name)`, `COLLATE NOCASE`, copies without the #2321 fold, a dash-only fold | one key (`artist_name_key`, the catalogue's `name_key`) and one lookup (`artist_ids_named`) | 🔷 this PR (#NEW) |
| "Same credit, spelling aside?" (Re-tag, Artist Merge Review) | two functions, one transliterated (王菲 equalled 王非) | one (`credit_name_key`), built on the name key | 🔷 this PR (#NEW) |
| "A Various Artists credit?" (path planner, VA guard, repair worker) | hand-written lists | `is_various_artists_name` | 🔷 this PR (#NEW) |
| BPM apply (Metadata Gap) | wrote the bpm with the repair worker's own codec | catalogue first, then `retag.write_approved(['bpm'])`: the file still changes on approve | 🔷 this PR (#NEW) |
| AcoustID mismatch "retag" | re-homed the file in the catalogue, then wrote title and artist with its own field set | the same re-home, then `retag.write_approved(['title', 'artist', 'artists'])`: never album artist (#1289) | 🔷 this PR (#NEW) |
| Track Number Repair, Album Release Year, MBID Mismatch, Album Tag Consistency | detect from the files, approve writes / renames with the job's own codec | detection from the catalogue, then the projection writers, by the road the finding promises | 🚧 to do |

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

## 🚧 Still to do

The road is built now (`retag.write_approved` next to `request_projection`),
and BPM apply, Fix Unknown Artists and AcoustID "retag" are on it. What is left in the orange
box needs more than swapping its write, because those jobs also **detect
from the files**, not the catalogue:

```mermaid
flowchart LR
    classDef step fill:#1d5fd1,stroke:#0b3a8f,color:#ffffff
    classDef todo fill:#e8590c,stroke:#a33a00,color:#ffffff,stroke-dasharray:6 4
    A["🚧 detects from file tags"]:::todo --> B["detect from the catalogue<br/>(stored snapshots, stored evidence)"]:::step
    B --> C["heal the catalogue, commit"]:::step
    C --> D["the road the finding promises:<br/>write_approved or request_projection"]:::step
```

1. **Album MBID mismatch, Album Tag Consistency:** they compare a file with
   the other files of its album (the majority of the files is not the
   truth). For album and album artist that is the question Re-tag's tag check
   already asks against the catalogue, so Album Tag Consistency would fold
   into it, a job users see goes away: decided apart. The album MBID needs
   the catalogue's release id as the truth and Re-tag projecting it.
2. **Track Number Repair, Album Release Year:** they detect from file tags
   and fetch tracklists in the scan, so their detection moves to the
   catalogue first, and the original-date tags (#2053) need a catalogue
   field before Re-tag can project them. Big, each its own PR.

Each step deletes a tag codec or a mover from a job and adds no new rule.
