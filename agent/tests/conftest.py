import os

import pytest

from evals import dataset
from evals.db import EvalDatabase


@pytest.fixture(scope="session")
def ds() -> dataset.Dataset:
    return dataset.load()


@pytest.fixture(scope="session")
def eval_db(ds: dataset.Dataset) -> EvalDatabase:
    """需要真实 PostgreSQL；没有设置 EVAL_DB_URL 时跳过。"""
    url = os.environ.get("EVAL_DB_URL")
    if not url:
        pytest.skip("未设置 EVAL_DB_URL")
    db = EvalDatabase(url, ds, prefix="kurumi_evaltest")
    db.prepare()
    return db
