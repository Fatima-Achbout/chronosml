"""T-053: application/db/init.sql matches CONTRACT section 6."""
import re
import subprocess
import time
import uuid

import pytest

from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, require_docker, run

INIT_SQL = REPO_ROOT / "application" / "db" / "init.sql"
FIXTURE_SQL = REPO_ROOT / "tests" / "fixtures" / "db" / "init.sql"
CONTRACT = REPO_ROOT / "docs" / "CONTRACT.md"

PASSWORD = "dev-only-test-password"  # throwaway container, never reused


def _statements(sql):
    sql = re.sub(r"--[^\n]*", "", sql)
    parts = (re.sub(r"\s+", " ", p).strip() for p in sql.split(";"))
    return [p for p in parts if p]


def _contract_sql():
    text = CONTRACT.read_text(encoding="utf-8")
    section = text.split("## 6. PostgreSQL decision table", 1)[1].split("\n## 7.", 1)[0]
    match = re.search(r"```sql\n(.*?)```", section, re.S)
    assert match, "CONTRACT section 6 has no sql block"
    return match.group(1)


def test_init_sql_exists_with_header():
    text = INIT_SQL.read_text(encoding="utf-8")
    head = text.split("CREATE", 1)[0]
    for word in ("Engineer 2", "v1.0", "/docker-entrypoint-initdb.d/01-init.sql", "Idempotent"):
        assert word in head, word
    assert head.lstrip().startswith("--")


def test_statements_equal_contract_section_6():
    got = _statements(INIT_SQL.read_text(encoding="utf-8"))
    assert len(got) == 3
    assert got == _statements(_contract_sql())


def test_statements_equal_fixture():
    assert _statements(INIT_SQL.read_text(encoding="utf-8")) == _statements(
        FIXTURE_SQL.read_text(encoding="utf-8")
    )


def test_readme_documents_mounts_and_rules():
    text = (REPO_ROOT / "application" / "db" / "README.md").read_text(encoding="utf-8")
    for word in ("01-init.sql", "postgres.initSql", "fileParameters", "ADR-0006",
                 "ON CONFLICT (transaction_id) DO NOTHING"):
        assert word in text, word


@pytest.fixture
def pg():
    import psycopg

    require_docker()
    uid = uuid.uuid4().hex[:10]
    net = f"t053-net-{uid}"
    name = f"t053-pg-{uid}"
    res = run(["docker", "network", "create", net])
    assert res.returncode == 0, res.stderr
    try:
        res = run([
            "docker", "run", "-d", "--name", name, "--network", net,
            "-e", f"POSTGRES_PASSWORD={PASSWORD}", "-e", "POSTGRES_DB=chronosml",
            "-p", "127.0.0.1::5432",
            "-v", f"{INIT_SQL.as_posix()}:/docker-entrypoint-initdb.d/01-init.sql:ro",
            PINNED_IMAGES["postgres"],
        ])
        assert res.returncode == 0, res.stderr
        port = run(["docker", "port", name, "5432/tcp"]).stdout.strip().splitlines()[0].rsplit(":", 1)[1]
        dsn = f"host=127.0.0.1 port={port} dbname=chronosml user=postgres password={PASSWORD} connect_timeout=3"
        deadline = time.time() + 120
        conn = None
        while time.time() < deadline:
            try:
                conn = psycopg.connect(dsn, autocommit=True)
                with conn.cursor() as cur:
                    cur.execute("SELECT to_regclass('public.decisions')")
                    if cur.fetchone()[0] is not None:
                        break
                conn.close()
                conn = None
            except psycopg.OperationalError:
                conn = None
            time.sleep(1)
        if conn is None:
            logs = run(["docker", "logs", name]).stdout
            pytest.fail("postgres did not become ready with the decisions table:\n" + logs[-2000:])
        try:
            yield conn
        finally:
            conn.close()
    finally:
        subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True)
        subprocess.run(["docker", "network", "rm", net], capture_output=True)


def _row(n=None, **over):
    row = {
        "tid": str(uuid.uuid4()), "eid": str(uuid.uuid4()), "ref": "kafka:transactions:2:1",
        "score": 0.5, "dec": "legit", "mv": "v1", "label": None,
    }
    row.update(over)
    return row


INSERT = (
    "INSERT INTO decisions (transaction_id, event_id, features_ref, fraud_score, decision, "
    "model_version, label, event_timestamp) VALUES "
    "(%(tid)s, %(eid)s, %(ref)s, %(score)s, %(dec)s, %(mv)s, %(label)s, now()) "
)


@pytest.mark.live
def test_live_columns(pg):
    with pg.cursor() as cur:
        cur.execute(
            "SELECT column_name, data_type, is_nullable, column_default "
            "FROM information_schema.columns WHERE table_schema='public' AND table_name='decisions' "
            "ORDER BY ordinal_position"
        )
        rows = cur.fetchall()
    got = [(c, t, n) for c, t, n, _ in rows]
    assert got == [
        ("transaction_id", "uuid", "NO"),
        ("event_id", "uuid", "NO"),
        ("features_ref", "text", "NO"),
        ("fraud_score", "double precision", "NO"),
        ("decision", "text", "NO"),
        ("model_version", "text", "NO"),
        ("label", "smallint", "YES"),
        ("event_timestamp", "timestamp with time zone", "NO"),
        ("created_at", "timestamp with time zone", "NO"),
    ]
    defaults = {c: d for c, _, _, d in rows}
    assert defaults["created_at"] == "now()"
    assert all(d is None for c, d in defaults.items() if c != "created_at")
    with pg.cursor() as cur:
        cur.execute(
            "SELECT a.attname FROM pg_index i JOIN pg_attribute a "
            "ON a.attrelid=i.indrelid AND a.attnum = ANY(i.indkey) "
            "WHERE i.indrelid='public.decisions'::regclass AND i.indisprimary"
        )
        assert [r[0] for r in cur.fetchall()] == ["transaction_id"]


@pytest.mark.live
def test_live_indexes(pg):
    with pg.cursor() as cur:
        cur.execute("SELECT indexname, indexdef FROM pg_indexes WHERE tablename='decisions'")
        idx = dict(cur.fetchall())
    assert "(created_at)" in idx["idx_decisions_created_at"]
    assert "(model_version)" in idx["idx_decisions_model_version"]


@pytest.mark.live
def test_live_on_conflict_keeps_one_row(pg):
    row = _row()
    with pg.cursor() as cur:
        for _ in range(2):
            cur.execute(INSERT + "ON CONFLICT (transaction_id) DO NOTHING", row)
        cur.execute("SELECT count(*), min(created_at) IS NOT NULL FROM decisions WHERE transaction_id=%s",
                    (row["tid"],))
        assert cur.fetchone() == (1, True)


@pytest.mark.live
@pytest.mark.parametrize("over", [{"score": 1.5}, {"dec": "maybe"}, {"label": 2}],
                         ids=["fraud_score_1.5", "decision_maybe", "label_2"])
def test_live_check_violations(pg, over):
    import psycopg

    with pg.cursor() as cur:
        with pytest.raises(psycopg.errors.CheckViolation):
            cur.execute(INSERT, _row(**over))
        cur.execute("SELECT count(*) FROM decisions")
        assert cur.fetchone()[0] == 0


@pytest.mark.live
def test_live_second_run_succeeds(pg):
    with pg.cursor() as cur:
        cur.execute(INSERT, _row())
        cur.execute(INIT_SQL.read_text(encoding="utf-8"))
        cur.execute("SELECT count(*) FROM decisions")
        assert cur.fetchone()[0] == 1
