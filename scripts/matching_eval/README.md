# matching evaluation set

the soulseek matcher scored against soulseek's own history: files it took,
labelled by what happened after.

- `match`: imported, every check passed (`strength: acoustid` when AcoustID confirmed it)
- `wrong`: AcoustID heard another recording and the file was quarantined

files quarantined for being broken or for quality are left out, as are
streaming grabs and files from whole-album downloads (the matcher judged the
folder, not the name). each song lands on one side, `dev` (look and tune) or
`held_out` (check only), so tuning can't learn a held-out answer.

build it (reads the database read-only; drops peer names, keeps the last
four parts of a path):

    python scripts/matching_eval/harvest.py --db database/music_library.db --out scrap/matching_eval.jsonl

score the matcher (the floors in the test fail a change that takes fewer right
files or catches fewer wrong ones than today):

    python -m pytest tests/matching/test_matching_eval_set.py -s

point `SOULSYNC_MATCH_EVAL` at a set somewhere else. a wrong file whose name is
exactly the wanted song (a mislabelled upload, or an AcoustID false alarm)
can't be caught from the name, so it's counted apart and never held against
the matcher.

baseline, Dec 1 2026 (held_out): right files taken 98.1%, wrong files named
as another song caught 18.5% (5/27). the catch rate is the place to improve.
