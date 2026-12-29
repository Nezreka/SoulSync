"""Bootstrap contract tests + stateful fenced lease state-machine oracle (Phase 8.1 & 8.3)."""

from __future__ import annotations

import random
import sqlite3
from typing import Dict, Optional, Tuple

from core.api_contract import API_CONTRACT_VERSION, API_FEATURES, build_bootstrap_payload


def test_bootstrap_contract_shape_and_invariants(monkeypatch):
    monkeypatch.delenv("SOULSYNC_SAFE_MODE", raising=False)
    payload = build_bootstrap_payload(
        server_version="3.8.0",
        sides_state={"music": True, "movies": False},
        mcp_enabled=True,
    )
    assert payload["ok"] is True
    assert payload["api"]["version"] == API_CONTRACT_VERSION == 1
    assert set(API_FEATURES).issubset(set(payload["api"]["features"]))
    assert payload["server"]["version"] == "3.8.0"
    assert payload["server"]["safe_mode"] is False
    assert payload["server"]["mcp_enabled"] is True

    monkeypatch.setenv("SOULSYNC_SAFE_MODE", "true")
    safe_payload = build_bootstrap_payload()
    assert safe_payload["server"]["safe_mode"] is True


def test_stateful_fenced_lease_oracle_matches_reference_model(tmp_path):
    """Stateful randomized state-machine oracle verifying SQLite fenced
    (worker, generation) lease semantics against a pure-Python reference model."""
    db_path = tmp_path / "oracle_queue.db"
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    conn.execute(
        """
        CREATE TABLE jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            status TEXT NOT NULL,
            worker TEXT,
            gen INTEGER NOT NULL DEFAULT 0,
            lease_until INTEGER
        )
        """
    )

    # Pure-Python reference model: {job_id: [status, worker, gen, lease_until]}
    model: Dict[int, list] = {}
    stale_tokens: list[Tuple[int, str, int]] = []
    rng = random.Random(20260808)
    now = 100

    try:
        for _step in range(250):
            now += rng.randint(0, 5)
            op = rng.choice(["enqueue", "claim", "heartbeat", "complete", "reap", "stale_complete"])

            if op == "enqueue":
                conn.execute("BEGIN IMMEDIATE")
                cur = conn.execute("INSERT INTO jobs (status, gen) VALUES ('queued', 0)")
                jid = int(cur.lastrowid)
                conn.execute("COMMIT")
                model[jid] = ["queued", None, 0, None]

            elif op == "claim":
                worker = f"w{rng.randint(1, 3)}"
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "UPDATE jobs SET status='running', worker=?, gen=gen+1, lease_until=? "
                    "WHERE id = (SELECT id FROM jobs WHERE status='queued' ORDER BY id ASC LIMIT 1) "
                    "RETURNING id, worker, gen, lease_until",
                    (worker, now + 10),
                ).fetchone()
                conn.execute("COMMIT")

                queued_ids = sorted(j for j, st in model.items() if st[0] == "queued")
                if not queued_ids:
                    assert row is None
                else:
                    expected_id = queued_ids[0]
                    assert row is not None and row[0] == expected_id
                    model[expected_id][0] = "running"
                    model[expected_id][1] = worker
                    model[expected_id][2] += 1
                    model[expected_id][3] = now + 10
                    assert row == (expected_id, worker, model[expected_id][2], now + 10)

            elif op == "reap":
                conn.execute("BEGIN IMMEDIATE")
                reaped = conn.execute(
                    "SELECT id, worker, gen FROM jobs WHERE status='running' AND lease_until <= ?",
                    (now,),
                ).fetchall()
                for jid, w, g in reaped:
                    stale_tokens.append((jid, w, g))
                conn.execute(
                    "UPDATE jobs SET status='queued', worker=NULL, lease_until=NULL "
                    "WHERE status='running' AND lease_until <= ?",
                    (now,),
                )
                conn.execute("COMMIT")

                for jid, st in model.items():
                    if st[0] == "running" and st[3] <= now:
                        st[0] = "queued"
                        st[1] = None
                        st[3] = None

            elif op == "heartbeat":
                running = [j for j, st in model.items() if st[0] == "running"]
                if running:
                    jid = rng.choice(running)
                    _, w, g, _ = model[jid]
                    conn.execute("BEGIN IMMEDIATE")
                    cur = conn.execute(
                        "UPDATE jobs SET lease_until=? WHERE id=? AND worker=? AND gen=? AND status='running'",
                        (now + 10, jid, w, g),
                    )
                    conn.execute("COMMIT")
                    assert cur.rowcount == 1
                    model[jid][3] = now + 10

            elif op == "complete":
                running = [j for j, st in model.items() if st[0] == "running"]
                if running:
                    jid = rng.choice(running)
                    _, w, g, _ = model[jid]
                    conn.execute("BEGIN IMMEDIATE")
                    cur = conn.execute(
                        "UPDATE jobs SET status='completed' WHERE id=? AND worker=? AND gen=? AND status='running'",
                        (jid, w, g),
                    )
                    conn.execute("COMMIT")
                    assert cur.rowcount == 1
                    model[jid][0] = "completed"

            elif op == "stale_complete" and stale_tokens:
                jid, old_w, old_g = rng.choice(stale_tokens)
                conn.execute("BEGIN IMMEDIATE")
                cur = conn.execute(
                    "UPDATE jobs SET status='completed' WHERE id=? AND worker=? AND gen=? AND status='running'",
                    (jid, old_w, old_g),
                )
                conn.execute("COMMIT")
                # Fencing invariant: a reaped token MUST NEVER mutate a job again
                assert cur.rowcount == 0

            # Full state equivalence check between SQLite and reference model every step
            rows = conn.execute("SELECT id, status, worker, gen, lease_until FROM jobs ORDER BY id").fetchall()
            expected_rows = [
                (jid, st[0], st[1], st[2], st[3])
                for jid, st in sorted(model.items())
            ]
            assert rows == expected_rows
    finally:
        conn.close()
