"""app/contract/generated.py 必须和契约一致：契约改了要重新生成。"""

import yaml

from app.contract import gen
from app.contract.generated import OPERATIONS


def test_generated_code_is_up_to_date():
    assert gen.OUTPUT.read_text(encoding="utf-8") == gen.generate(), \
        "运行 uv run python -m app.contract.gen 重新生成 app/contract/generated.py"


def test_every_operation_in_the_contract_is_generated():
    spec = yaml.safe_load(gen.CONTRACT.read_text(encoding="utf-8"))
    ops = {op["operationId"]: (m.upper(), p) for p, item in spec["paths"].items() for m, op in item.items()}
    assert {n: (o.method, o.path) for n, o in OPERATIONS.items()} == ops


def test_python_keyword_parameter_keeps_its_name_on_the_wire():
    args = OPERATIONS["get_daily_bars"].args.model_validate({"stockNumber": "000001", "from": "2026-10-01"})
    assert args.model_dump(mode="json", by_alias=True, exclude_none=True)["from"] == "2026-10-01"


def test_nullable_fields_accept_null():
    quote = OPERATIONS["get_realtime_quote"].response.model_validate({
        "stockNumber": "000001", "stockName": None, "price": 11.2, "priceTime": "2026-10-27T15:00:00+08:00",
        "prevClose": None, "change": None, "changePct": None, "turnoverRate": None,
    })
    assert quote.prevClose is None


def _contract(tmp_path, spec):
    path = tmp_path / "contract.yaml"
    path.write_text(yaml.safe_dump(spec, allow_unicode=True), encoding="utf-8")
    return path


def _spec(**override):
    spec = {
        "info": {"version": "v1"},
        "paths": {"/x": {"get": {"operationId": "get_x", "responses": {"200": {"content": {"application/json": {
            "schema": {"$ref": "#/components/schemas/X"}}}}}}}},
        "components": {"schemas": {"X": {"type": "object", "properties": {"a": {"type": "string"}}}}},
    }
    spec.update(override)
    return spec


def test_generator_rejects_unsupported_contracts_with_a_readable_error(tmp_path):
    import pytest

    empty = _spec(components={"schemas": {"X": {"type": "object"}}})
    with pytest.raises(ValueError, match="空对象"):
        gen.generate(_contract(tmp_path, empty))

    path_level = _spec()
    path_level["paths"]["/x"]["parameters"] = []
    with pytest.raises(ValueError, match="路径级别"):
        gen.generate(_contract(tmp_path, path_level))

    created = _spec()
    op = created["paths"]["/x"]["get"]
    op["responses"] = {"201": op["responses"]["200"]}
    with pytest.raises(ValueError, match="get_x: 需要 200"):
        gen.generate(_contract(tmp_path, created))


def test_response_field_constraints_are_kept(tmp_path):
    spec = _spec(components={"schemas": {"X": {"type": "object", "properties": {
        "a": {"type": "string", "maxLength": 3, "description": "说明"}}}}})
    assert "a: str = Field(max_length=3, description='说明')" in gen.generate(_contract(tmp_path, spec))
