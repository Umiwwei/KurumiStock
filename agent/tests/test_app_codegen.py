"""app/contract/generated.py 必须和契约一致：契约改了要重新生成。"""

import pytest
import yaml
from pydantic import ValidationError

from app.contract import gen
from app.contract.generated import OPERATIONS, SERVICE_OPERATIONS, WRITE_OPERATIONS


def test_generated_code_is_up_to_date():
    assert gen.OUTPUT.read_text(encoding="utf-8") == gen.generate(), \
        "运行 uv run python -m app.contract.gen 重新生成 app/contract/generated.py"


def test_every_operation_in_the_contract_is_generated():
    spec = yaml.safe_load(gen.CONTRACT.read_text(encoding="utf-8"))
    ops = {op["operationId"]: (m.upper(), p) for p, item in spec["paths"].items() for m, op in item.items()}
    generated = {**OPERATIONS, **SERVICE_OPERATIONS, **WRITE_OPERATIONS}
    assert {n: (o.method, o.path) for n, o in generated.items()} == ops
    assert len(generated) == len(OPERATIONS) + len(SERVICE_OPERATIONS) + len(WRITE_OPERATIONS)


def test_service_operation_has_header_argument_and_json_body():
    op = SERVICE_OPERATIONS["write_memories"]
    assert op.body is not None and op.params_in == {"Idempotency-Key": "header"}
    args = op.args.model_validate({"Idempotency-Key": "turn-1"})
    assert args.model_dump(by_alias=True) == {"Idempotency-Key": "turn-1"}
    body = op.body.model_validate({"upserts": [{"kind": "fact", "content": "用户是程序员", "source": "inferred"}],
                                   "deletes": [3]})
    assert body.upserts[0].kind == "fact"
    with pytest.raises(ValidationError):
        op.args.model_validate({"Idempotency-Key": "bad key!"})
    with pytest.raises(ValidationError):
        op.body.model_validate({"upserts": [{"kind": "memo", "content": "x", "source": "inferred"}], "deletes": []})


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
        "paths": {"/x": {"get": {"operationId": "get_x", "x-agent-content-source": "business",
                                  "responses": {"200": {"content": {"application/json": {
            "schema": {"$ref": "#/components/schemas/X"}}}}}}}},
        "components": {"schemas": {"X": {"type": "object", "properties": {"a": {"type": "string"}}}}},
    }
    spec.update(override)
    return spec


def test_generator_rejects_unsupported_contracts_with_a_readable_error(tmp_path):
    empty = _spec(components={"schemas": {"X": {"type": "object"}}})
    with pytest.raises(ValueError, match="空对象"):
        gen.generate(_contract(tmp_path, empty))

    path_level = _spec()
    path_level["paths"]["/x"]["parameters"] = []
    with pytest.raises(ValueError, match="路径级别"):
        gen.generate(_contract(tmp_path, path_level))

    # 模型工具不能有请求头参数或请求体；服务接口（x-agent-tool: false）可以
    header = _spec()
    header["paths"]["/x"]["get"]["parameters"] = [
        {"in": "header", "name": "Idempotency-Key", "required": True, "schema": {"type": "string"}}]
    with pytest.raises(ValueError, match="in=header"):
        gen.generate(_contract(tmp_path, header))
    body = _spec()
    body["paths"]["/x"]["get"]["requestBody"] = {
        "required": True, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/X"}}}}
    with pytest.raises(ValueError, match="请求体"):
        gen.generate(_contract(tmp_path, body))
    body["paths"]["/x"]["get"]["x-agent-tool"] = "false"
    header["paths"]["/x"]["get"]["x-agent-tool"] = "false"
    assert "SERVICE_OPERATIONS" in gen.generate(_contract(tmp_path, body))
    assert "alias='Idempotency-Key'" in gen.generate(_contract(tmp_path, header))
    bad_flag = _spec()
    # 写工具（x-agent-tool: write）：必须有请求体和必填的幂等键，请求体模型拒绝多余字段，不进 OPERATIONS
    write = _spec()
    op = write["paths"]["/x"]["get"]
    op["x-agent-tool"] = "write"
    with pytest.raises(ValueError, match="写工具的参数放在请求体里"):
        gen.generate(_contract(tmp_path, write))
    op["requestBody"] = body["paths"]["/x"]["get"]["requestBody"]
    with pytest.raises(ValueError, match="Idempotency-Key"):
        gen.generate(_contract(tmp_path, write))
    op["parameters"] = header["paths"]["/x"]["get"]["parameters"]
    code = gen.generate(_contract(tmp_path, write))
    assert "class X(_Args):" in code
    tables = code.split("WRITE_OPERATIONS: dict[str, Operation] = {")
    assert "'get_x'" not in tables[0] and "'get_x'" in tables[1].split("SERVICE_OPERATIONS")[0]

    bad_flag["paths"]["/x"]["get"]["x-agent-tool"] = "maybe"
    with pytest.raises(ValueError, match="x-agent-tool"):
        gen.generate(_contract(tmp_path, bad_flag))

    created = _spec()
    op = created["paths"]["/x"]["get"]
    op["responses"] = {"201": op["responses"]["200"]}
    with pytest.raises(ValueError, match="get_x: 需要 200"):
        gen.generate(_contract(tmp_path, created))


def test_response_field_constraints_are_kept(tmp_path):
    spec = _spec(components={"schemas": {"X": {"type": "object", "properties": {
        "a": {"type": "string", "maxLength": 3, "description": "说明"}}}}})
    assert "a: str = Field(max_length=3, description='说明')" in gen.generate(_contract(tmp_path, spec))
