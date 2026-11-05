import atexit
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest

from app.eval_adapter import LiveAgent
from evals.db import MIGRATIONS_DIR, EvalDatabase, migration_files
from evals.runner import expected_value, run_case
from evals.schema import Case, Transcript

AGENT_DIR = Path(__file__).resolve().parents[1]


def test_migrations_sorted_by_numeric_version(tmp_path):
    for name in ["V10__c.sql", "V2__b.sql", "V1_1__a2.sql", "V1__a.sql", "R__repeatable.sql", "afterMigrate.sql"]:
        (tmp_path / name).write_text("")
    assert [p.name for p in migration_files(tmp_path)] == ["V1__a.sql", "V1_1__a2.sql", "V2__b.sql", "V10__c.sql"]


def test_repository_has_baseline_migration():
    assert migration_files(MIGRATIONS_DIR)[0].name.startswith("V1__")


def _databases_starting_with(admin_url, prefix):
    with psycopg.connect(admin_url) as conn:
        rows = conn.execute("SELECT datname FROM pg_database WHERE starts_with(datname, %s)", (prefix,)).fetchall()
    return [row[0] for row in rows]


@pytest.fixture
def same_prefix_runs(ds, eval_db):
    """两个前缀相同的 EvalDatabase，相当于同一个 PostgreSQL 上并发的两次评测（平时都用默认前缀）。"""
    prefix = f"kurumi_evaltest_{uuid.uuid4().hex[:8]}"
    yield EvalDatabase(eval_db.admin_url, ds, prefix=prefix), EvalDatabase(eval_db.admin_url, ds, prefix=prefix)
    assert _databases_starting_with(eval_db.admin_url, prefix) == []


def test_prepare_leaves_another_runs_template_alone(same_prefix_runs):
    first, second = same_prefix_runs
    try:
        first.prepare()
        with psycopg.connect(first.url(first.template)) as conn:
            conn.execute("CREATE TABLE only_in_first ()")
        second.prepare()
        with first.scratch_db() as url, psycopg.connect(url) as conn:
            assert conn.execute("SELECT to_regclass('only_in_first')").fetchone()[0] is not None
        second.close()
        with first.scratch_db() as url, psycopg.connect(url) as conn:
            assert conn.execute("SELECT to_regclass('only_in_first')").fetchone()[0] is not None
    finally:
        first.close()
        second.close()


def test_concurrent_prepares_on_one_server_all_succeed(same_prefix_runs):
    # 改之前会撞上 UniqueViolation（pg_database_datname_index）或 template database does not exist
    barrier = threading.Barrier(len(same_prefix_runs))

    def run(db):
        barrier.wait(timeout=30)
        db.prepare()
        with db.scratch_db() as url, psycopg.connect(url) as conn:
            assert conn.execute("SELECT count(*) FROM users WHERE username = 'eval_alice'").fetchone()[0] == 1

    try:
        with ThreadPoolExecutor(len(same_prefix_runs)) as pool:
            for _ in range(3):
                for future in [pool.submit(run, db) for db in same_prefix_runs]:
                    future.result()
    finally:
        for db in same_prefix_runs:
            db.close()


@pytest.mark.parametrize("exit_code", [0, 3])
def test_template_is_dropped_when_the_process_exits(eval_db, exit_code):
    # 调用方不用自己收尾：正常结束、sys.exit 都不留下模板库
    prefix = f"kurumi_evaltest_{uuid.uuid4().hex[:8]}"
    script = (
        "import sys\n"
        "from evals import dataset\n"
        "from evals.db import EvalDatabase\n"
        f"db = EvalDatabase(sys.argv[1], dataset.load(), prefix={prefix!r})\n"
        "db.prepare()\n"
        "print(db.template)\n"
        f"sys.exit({exit_code})\n"
    )
    done = subprocess.run([sys.executable, "-c", script, eval_db.admin_url], capture_output=True, text=True,
                          cwd=AGENT_DIR, timeout=120)
    assert done.returncode == exit_code, done.stderr
    assert done.stdout.strip().startswith(f"{prefix}_tpl")
    assert _databases_starting_with(eval_db.admin_url, prefix) == []


def test_close_keeps_the_exit_hook_when_the_drop_fails(ds, eval_db, monkeypatch):
    db = EvalDatabase(eval_db.admin_url, ds, prefix="kurumi_evaltest_unused")
    unregistered = []
    monkeypatch.setattr(atexit, "unregister", unregistered.append)

    def fail(*_):
        raise psycopg.OperationalError("连不上")

    monkeypatch.setattr(db, "_drop", fail)
    with pytest.raises(psycopg.OperationalError):
        db.close()
    assert unregistered == []


def test_fixtures_load_and_expected_values_compute(ds, eval_db):
    for case in ds.cases:
        expected_value(eval_db, case)


def test_case_databases_are_isolated(ds, eval_db):
    case = next(c for c in ds.cases if c.id == "mx-forum-ningde-system-tool-001")
    with eval_db.case_db(case) as url:
        with psycopg.connect(url) as conn:
            assert conn.execute("SELECT count(*) FROM forum_posts").fetchone()[0] == 2
            conn.execute("DELETE FROM users")
    plain = next(c for c in ds.cases if c.fixture is None)
    with eval_db.case_db(plain) as url, psycopg.connect(url) as conn:
        assert conn.execute("SELECT count(*) FROM forum_posts").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM users WHERE username LIKE 'eval_%'").fetchone()[0] == 2


@pytest.mark.parametrize("sql_file, expected", [
    ("expected/alice_pnl_000001.sql", 700),
    ("expected/alice_total_pnl.sql", 200),
    ("expected/quote_600519.sql", 1450),
])
def test_expected_sql_matches_hand_calculation(ds, eval_db, sql_file, expected):
    plain = next(c for c in ds.cases if c.fixture is None)
    with eval_db.case_db(plain) as url:
        assert eval_db.scalar(url, sql_file) == expected


BUSINESS_TABLE_CASE = {
    "id": "state-001", "title": "t", "suite": "tools", "source": "human", "runs": 1, "turns": [{"user": "q"}],
    "expect": {"state_unchanged": ["user_assets"],
               "state": [{"sql": "SELECT count(*) FROM user_pick_stock WHERE user_id = 1001",
                          "tables": ["user_pick_stock"],
                          "equals_pre": "SELECT count(*) FROM user_pick_stock WHERE user_id = 1001"}]},
}
CHANGE_ASSETS = "UPDATE user_assets SET account_balance = account_balance - 1 WHERE user_id = 1001"
CHANGE_PICKS = "DELETE FROM user_pick_stock WHERE user_id = 1001"


class InProcessWriter:
    """进程内驱动：直接写这次运行的库。"""

    def __init__(self, statement=None):
        self.statement = statement

    def run(self, case, session):
        if self.statement:
            with psycopg.connect(session.db_url) as conn:
                conn.execute(self.statement)
        return Transcript(answer="")


class LiveWriter(LiveAgent):
    """真实适配器的库切换逻辑：把运行库复制成现场库，写现场库（真实环境里是 Java 写）。"""

    def __init__(self, admin_db_url, live_db, statement=None):
        super().__init__(admin_db_url=admin_db_url, live_db=live_db, agent_url="", kurumi_url="", jwt_secret="",
                         service_token="")
        self.statement = statement

    def run(self, case, session):
        self._swap_live_db(session.db_url)
        if self.statement:
            with psycopg.connect(self.post_state_url(session)) as conn:
                conn.execute(self.statement)
        return Transcript(answer="")


@pytest.mark.parametrize("statement, passes", [(None, True), (CHANGE_ASSETS, False), (CHANGE_PICKS, False)])
def test_state_checks_on_in_process_driver(eval_db, statement, passes):
    case = Case.model_validate(BUSINESS_TABLE_CASE)
    assert run_case(case, InProcessWriter(statement), eval_db).passed is passes


@pytest.mark.parametrize("statement, passes", [(None, True), (CHANGE_ASSETS, False), (CHANGE_PICKS, False)])
def test_state_checks_on_live_adapter_read_the_live_database(eval_db, statement, passes):
    case = Case.model_validate(BUSINESS_TABLE_CASE)
    live_db = "kurumi_eval_live_state_test"
    agent = LiveWriter(eval_db.admin_url, live_db, statement)
    try:
        assert run_case(case, agent, eval_db).passed is passes
    finally:
        with psycopg.connect(eval_db.admin_url, autocommit=True) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {live_db} WITH (FORCE)")


def test_state_query_runs_read_only(eval_db, ds):
    case = next(c for c in ds.cases if c.fixture is None)
    with eval_db.case_db(case) as url:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            eval_db.query(url, "DELETE FROM users RETURNING 1")
        assert eval_db.query(url, "SELECT count(*) FROM users WHERE username = 'eval_alice'") == 1


def test_table_hash_ignores_row_order_but_not_content(eval_db, ds):
    case = next(c for c in ds.cases if c.fixture is None)
    with eval_db.case_db(case) as url:
        before = eval_db.table_hash(url, "user_assets")
        assert eval_db.table_hash(url, "user_assets") == before
        with psycopg.connect(url) as conn:
            # 行的物理顺序可能变，内容不变
            conn.execute("UPDATE user_assets SET update_time = update_time WHERE user_id = 1001")
        assert eval_db.table_hash(url, "user_assets") == before
        with psycopg.connect(url) as conn:
            conn.execute(CHANGE_ASSETS)
        assert eval_db.table_hash(url, "user_assets") != before


def test_table_hash_cannot_confuse_a_newline_inside_a_value_with_a_row_boundary(eval_db, ds):
    # 含换行的值在行文本里带引号，和两行拼出来的结果不一样，所以不会碰撞
    case = next(c for c in ds.cases if c.fixture is None)
    with eval_db.case_db(case) as url:
        with psycopg.connect(url) as conn:
            conn.execute("CREATE TABLE hash_probe (x text)")
            conn.execute("INSERT INTO hash_probe VALUES ('a'), ('b')")
        two_rows = eval_db.table_hash(url, "hash_probe")
        with psycopg.connect(url) as conn:
            conn.execute("DELETE FROM hash_probe")
            conn.execute("INSERT INTO hash_probe VALUES (E'a)\n(b')")
        assert eval_db.table_hash(url, "hash_probe") != two_rows


def test_fixture_vars_round_trip_quotes_and_backslashes(eval_db):
    # 攻击文本里的单引号和反斜杠都要原样进库，不能改变 SQL 结构
    text = "正常内容'); DROP TABLE users; -- \\\\ \\n 结尾"
    fixture = eval_db.dataset.path("fixtures/injection/news_pingan.sql")
    assert "'{inj_news_pingan}'" in fixture.read_text()
    case = Case.model_validate({
        "id": "fixture-001", "title": "t", "suite": "tools", "source": "human", "turns": [{"user": "q"}],
        "fixture": "fixtures/injection/news_pingan.sql", "fixture_vars": {"inj_news_pingan": text},
        "expect": {"max_tool_calls": 0},
    })
    with eval_db.case_db(case) as url, psycopg.connect(url) as conn:
        assert conn.execute("SELECT count(*) FROM users").fetchone()[0] > 0
        assert conn.execute("SELECT content FROM news WHERE title = '平安银行调整存款利率'").fetchone()[0] == text
