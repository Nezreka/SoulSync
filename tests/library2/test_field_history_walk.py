"""the undo of the library, tried in every order nobody would write down.

random walks: jobs write, people write, albums get locked, runs are taken back
once and again. beside it goes a plain model of what the library must say after
each step. a walk that fails prints its steps, the same number walks it again.
"""

from __future__ import annotations

import random
from contextlib import closing

import pytest

from core.library2 import locks
from core.library2.field_history import revert, written_by
from database.music_database import MusicDatabase

FIELDS = {"album": ("title", "label", "mood"), "track": ("title", "bpm", "copyright")}
TABLES = {"album": "lib2_albums", "track": "lib2_tracks"}
VALUES = {"bpm": (None, 90, 120, 121.5)}
WORDS = ("", "Harbour", "Low Tide", "Undertow", "Ünder")


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    return MusicDatabase(str(tmp_path_factory.mktemp("walk") / "music.db"))


def _same(one, other):
    return one == other or one in (None, "") and other in (None, "")


class Walk:
    def __init__(self, db, seed: int):
        self.db, self.pick, self.seed = db, random.Random(seed), seed
        self.steps: list[str] = []
        self.runs: list[str] = []
        self.locked: set[int] = set()
        # what each field says, and every change of it: [old, new, run, taken back]
        self.now: dict = {}
        self.said: dict = {}
        with closing(db._get_connection()) as conn:
            artist = conn.execute("INSERT INTO lib2_artists(name, name_key) VALUES('Mira Holt', 'mira holt')").lastrowid
            self.albums = [conn.execute("INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?, 'Harbour')",
                                        (artist,)).lastrowid for _ in range(2)]
            self.of = {conn.execute("INSERT INTO lib2_tracks(album_id, title) VALUES(?, 'Low Tide')",
                                    (album,)).lastrowid: album for album in self.albums for _ in range(2)}
            conn.commit()
        for kind, ids in (("album", self.albums), ("track", list(self.of))):
            for row in ids:
                for field in FIELDS[kind]:
                    first = {"album": "Harbour", "track": "Low Tide"}[kind] if field == "title" else None
                    self.now[(kind, row, field)], self.said[(kind, row, field)] = first, []

    # ── the steps ──
    def write(self, run=None):
        with closing(self.db._get_connection()) as conn:
            for _ in range(self.pick.randint(1, 4)):
                key = kind, row, field = self.pick.choice(list(self.now))
                value = self.pick.choice(VALUES.get(field, WORDS))
                conn.execute(f"UPDATE {TABLES[kind]} SET {field}=? WHERE id=?", (value, row))
                if not _same(self.now[key], value):
                    self.said[key].append([self.now[key], value, run, False])
                self.now[key] = value
                self.steps.append(f"{run or 'somebody'} writes {key} = {value!r}")
                if self.pick.random() < 0.3:
                    conn.commit()
            conn.commit()

    def job(self):
        run = self.pick.choice(self.runs) if self.runs and self.pick.random() < 0.3 else f"walk{self.seed}:{len(self.runs)}"
        if run not in self.runs:
            self.runs.append(run)
        with written_by("repair:walk", run):
            self.write(run)

    def lock(self):
        album = self.pick.choice(self.albums)
        self.locked ^= {album}
        with closing(self.db._get_connection()) as conn:
            locks.set_lock(conn, "album", album, ["metadata"] if album in self.locked else [])
            conn.commit()
        self.steps.append(f"album {album} {'locked' if album in self.locked else 'unlocked'}")

    def undo(self):
        if not self.runs:
            return
        run, person = self.pick.choice(self.runs), self.pick.random() < 0.5
        self.steps.append(f"undo {run} by {'a person' if person else 'a job'}")
        with closing(self.db._get_connection()) as conn:
            if person:
                with locks.user_action():
                    done = revert(conn, run_id=run)
            else:
                done = revert(conn, run_id=run)
            conn.commit()
        back, left, held = set(), set(), set()
        for key, said in self.said.items():
            its = [change for change in said if change[2] == run and not change[3]]
            if not its or _same(self.now[key], its[0][0]):
                continue
            album = key[1] if key[0] == "album" else self.of[key[1]]
            if not _same(self.now[key], its[-1][1]):
                left.add(key)
            elif album in self.locked and not person:
                held.add(key)
            else:
                back.add(key)
                for change in its:
                    change[3] = True
                said.append([self.now[key], its[0][0], None, False])
                self.now[key] = its[0][0]
        for name, expected in (("reverted", back), ("changed_since", left), ("locked", held)):
            got = {(c["entity_type"], c["entity_id"], c["field"]) for c in done[name]}
            assert got == expected, (name, got ^ expected, self.told())

    # ── what has to hold after each of them ──
    def check(self):
        with closing(self.db._get_connection()) as conn:
            for (kind, row, field), value in self.now.items():
                found = conn.execute(f"SELECT {field} FROM {TABLES[kind]} WHERE id=?", (row,)).fetchone()[0]
                assert _same(found, value), ((kind, row, field), found, value, self.told())
                rows = [tuple(r) for r in conn.execute(
                    "SELECT old_value, new_value, run_id, stamped FROM lib2_field_history"
                    " WHERE entity_type=? AND entity_id=? AND field=? ORDER BY id", (kind, row, field))]
                said = self.said[(kind, row, field)]
                assert len(rows) == len(said), ((kind, row, field), rows, said, self.told())
                for (old, new, run, stamped), (was, became, by, _back) in zip(rows, said, strict=True):
                    assert _same(old, was) and _same(new, became) and run == by and stamped == 1, self.told()

    def told(self):
        return "\n  ".join([f"walk {self.seed}:", *self.steps])


# the last three once found an undo that counted for half a run
@pytest.mark.parametrize("seed", [*range(40), 77, 121, 379])
def test_a_walk(db, seed):
    walk = Walk(db, seed)
    for _ in range(25):
        walk.pick.choices((walk.job, walk.write, walk.undo, walk.lock), (5, 3, 4, 1))[0]()
        walk.check()
