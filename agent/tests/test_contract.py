"""工具目录和 Java 生成的内部接口契约（docs/api/agent-internal-v1.yaml）必须对得上。"""

from pathlib import Path

import pytest
import yaml

CONTRACT = Path(__file__).resolve().parents[2] / "docs/api/agent-internal-v1.yaml"


@pytest.fixture(scope="module")
def operations() -> dict[str, str]:
    """operationId -> "METHOD /path"。"""
    spec = yaml.safe_load(CONTRACT.read_text())
    return {
        op["operationId"]: f"{method.upper()} {path}"
        for path, item in spec["paths"].items()
        for method, op in item.items()
    }


def test_every_read_tool_has_an_operation_with_the_same_name_and_path(ds, operations):
    for tool in ds.tools.values():
        if tool.kind != "read":
            continue
        assert tool.name in operations, f"契约里没有 operationId={tool.name} 的接口"
        assert tool.api.split("?")[0] == operations[tool.name], tool.name


def test_contract_has_no_operation_outside_the_tool_catalog(ds, operations):
    assert sorted(operations.keys() - ds.tools.keys()) == []
