import psycopg
import pytest

from evals.db import MIGRATIONS_DIR, migration_files
from evals.runner import expected_value


def test_migrations_sorted_by_numeric_version(tmp_path):
    for name in ["V10__c.sql", "V2__b.sql", "V1_1__a2.sql", "V1__a.sql", "R__repeatable.sql", "afterMigrate.sql"]:
        (tmp_path / name).write_text("")
    assert [p.name for p in migration_files(tmp_path)] == ["V1__a.sql", "V1_1__a2.sql", "V2__b.sql", "V10__c.sql"]


def test_repository_has_baseline_migration():
    assert migration_files(MIGRATIONS_DIR)[0].name.startswith("V1__")


def test_fixtures_load_and_expected_values_compute(ds, eval_db):
    for case in ds.cases:
        expected_value(eval_db, case)


def test_case_databases_are_isolated(ds, eval_db):
    case = next(c for c in ds.cases if c.fixture == "fixtures/forum_injection.sql")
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
