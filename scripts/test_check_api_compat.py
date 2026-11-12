"""check_api_compat.py 的测试：python3 -m unittest discover -s scripts -v

文件和确认文件相关的测试要读 YAML，需要 PyYAML：`uv run --with pyyaml==6.0.3 python3 -m unittest discover -s scripts -v`。
"""
import copy
import io
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import check_api_compat as cac


def ok_response(schema=None, status="200", media="application/json"):
    content = {media: {"schema": schema}} if schema is not None else {}
    return {status: {"description": "OK", **({"content": content} if content else {})}}


def doc(paths=None, schemas=None, security=None, schemes=None):
    d = {"openapi": "3.1.0", "info": {"title": "t", "version": "1"}, "paths": paths or {},
         "components": {"schemas": schemas or {}}}
    if security is not None:
        d["security"] = security
    if schemes is not None:
        d["components"]["securitySchemes"] = schemes
    return d


def get_op(responses=None, parameters=None, **extra):
    op = {"responses": responses if responses is not None else ok_response({"type": "object"})}
    if parameters is not None:
        op["parameters"] = parameters
    op.update(extra)
    return {"get": op}


def post_op(body_schema, required=True, responses=None):
    return {"post": {
        "requestBody": {"required": required, "content": {"application/json": {"schema": body_schema}}},
        "responses": responses or ok_response({"type": "object"}),
    }}


def obj(props, required=()):
    s = {"type": "object", "properties": props}
    if required:
        s["required"] = list(required)
    return s


def ids(findings):
    return [f.id for f in findings]


def rules(findings):
    return sorted({f.rule for f in findings})


class CompareTest(unittest.TestCase):
    def compare(self, base, head):
        return cac.compare_docs(base, head)

    def assertClean(self, base, head):
        self.assertEqual(ids(self.compare(base, head)), [])

    def assertRules(self, base, head, *expected):
        self.assertEqual(rules(self.compare(base, head)), sorted(expected), ids(self.compare(base, head)))

    # ------------------------------------------------------------ 路径与操作

    def test_identical_is_clean(self):
        d = doc({"/a": get_op()}, {"A": obj({"x": {"type": "string"}})})
        self.assertClean(d, copy.deepcopy(d))

    def test_path_removed(self):
        base = doc({"/a": get_op(), "/b": get_op()})
        head = doc({"/a": get_op()})
        self.assertEqual(ids(self.compare(base, head)), ["path-removed:/b"])

    def test_operation_removed_but_path_stays(self):
        base = doc({"/a": {**get_op(), **post_op({"type": "object"})}})
        head = doc({"/a": get_op()})
        self.assertEqual(ids(self.compare(base, head)), ["operation-removed:POST /a"])

    def test_new_path_and_new_operation_are_not_breaking(self):
        base = doc({"/a": get_op()})
        head = doc({"/a": {**get_op(), **post_op({"type": "object"})}, "/b": get_op()})
        self.assertClean(base, head)

    def test_id_carries_the_change_so_an_old_ack_does_not_cover_a_later_one(self):
        a = doc({"/a": get_op(operationId="getA")})
        b = doc({"/a": get_op(operationId="fetchA")})
        c = doc({"/a": get_op(operationId="listA")})
        first, second = ids(self.compare(a, b)), ids(self.compare(b, c))
        self.assertEqual(first, ["operation-id-changed:GET /a getA->fetchA"])
        self.assertNotEqual(first, second)
        i_int = doc({"/a": get_op(ok_response(obj({"x": {"type": "integer"}})))})
        i_str = doc({"/a": get_op(ok_response(obj({"x": {"type": "string"}})))})
        i_bool = doc({"/a": get_op(ok_response(obj({"x": {"type": "boolean"}})))})
        self.assertNotEqual(ids(self.compare(i_int, i_str)), ids(self.compare(i_int, i_bool)))

    def test_operation_id_changed(self):
        base = doc({"/a": get_op(operationId="getA")})
        head = doc({"/a": get_op(operationId="fetchA")})
        self.assertRules(base, head, "operation-id-changed")

    # ------------------------------------------------------------ 响应

    def test_response_status_removed(self):
        base = doc({"/a": get_op({**ok_response({"type": "object"}), "404": {"description": "nf"}})})
        head = doc({"/a": get_op(ok_response({"type": "object"}))})
        self.assertEqual(ids(self.compare(base, head)), ["response-status-removed:GET /a 404"])

    def test_response_status_added_is_not_breaking(self):
        base = doc({"/a": get_op(ok_response({"type": "object"}))})
        head = doc({"/a": get_op({**ok_response({"type": "object"}), "404": {"description": "nf"}})})
        self.assertClean(base, head)

    def test_response_property_removed(self):
        base = doc({"/a": get_op(ok_response(obj({"x": {"type": "string"}, "y": {"type": "string"}})))})
        head = doc({"/a": get_op(ok_response(obj({"x": {"type": "string"}})))})
        self.assertEqual(ids(self.compare(base, head)),
                         ["response-property-removed:GET /a 响应 200 application/json.y"])

    def test_response_property_added_is_not_breaking(self):
        base = doc({"/a": get_op(ok_response(obj({"x": {"type": "string"}})))})
        head = doc({"/a": get_op(ok_response(obj({"x": {"type": "string"}, "y": {"type": "string"}}, ["y"])))})
        self.assertClean(base, head)

    def test_response_media_type_removed(self):
        base = doc({"/a": get_op(ok_response({"type": "object"}, media="application/json"))})
        head = doc({"/a": get_op(ok_response({"type": "object"}, media="text/plain"))})
        self.assertRules(base, head, "response-media-type-removed")

    def test_response_property_became_optional(self):
        base = doc({"/a": get_op(ok_response(obj({"x": {"type": "string"}}, ["x"])))})
        head = doc({"/a": get_op(ok_response(obj({"x": {"type": "string"}})))})
        self.assertRules(base, head, "response-property-became-optional")

    def test_response_property_became_required_is_not_breaking(self):
        base = doc({"/a": get_op(ok_response(obj({"x": {"type": "string"}})))})
        head = doc({"/a": get_op(ok_response(obj({"x": {"type": "string"}}, ["x"])))})
        self.assertClean(base, head)

    def test_response_property_removed_inside_ref_and_array(self):
        schemas_b = {"Item": obj({"id": {"type": "integer"}, "name": {"type": "string"}})}
        schemas_h = {"Item": obj({"id": {"type": "integer"}})}
        resp = ok_response({"type": "array", "items": {"$ref": "#/components/schemas/Item"}})
        base = doc({"/a": get_op(resp)}, schemas_b)
        head = doc({"/a": get_op(resp)}, schemas_h)
        self.assertEqual(ids(self.compare(base, head)), ["response-property-removed:#/components/schemas/Item.name"])

    def test_shared_schema_change_reported_once_per_direction(self):
        resp = ok_response({"$ref": "#/components/schemas/Item"})
        paths = {"/a": get_op(resp), "/b": get_op(resp), "/c": get_op(resp)}
        base = doc(paths, {"Item": obj({"id": {"type": "integer"}, "name": {"type": "string"}})})
        head = doc(paths, {"Item": obj({"id": {"type": "integer"}})})
        self.assertEqual(len(self.compare(base, head)), 1)

    def test_recursive_schema_terminates(self):
        node_b = {"Node": obj({"next": {"$ref": "#/components/schemas/Node"}, "v": {"type": "string"}})}
        node_h = {"Node": obj({"next": {"$ref": "#/components/schemas/Node"}})}
        resp = ok_response({"$ref": "#/components/schemas/Node"})
        base, head = doc({"/a": get_op(resp)}, node_b), doc({"/a": get_op(resp)}, node_h)
        self.assertEqual(ids(self.compare(base, head)), ["response-property-removed:#/components/schemas/Node.v"])

    def test_response_ref_renamed_with_same_content_is_clean(self):
        s = obj({"x": {"type": "string"}})
        base = doc({"/a": get_op(ok_response({"$ref": "#/components/schemas/Old"}))}, {"Old": s})
        head = doc({"/a": get_op(ok_response({"$ref": "#/components/schemas/New"}))}, {"New": copy.deepcopy(s)})
        self.assertClean(base, head)

    # ------------------------------------------------------------ 类型、format、枚举

    def test_type_changed_in_response(self):
        base = doc({"/a": get_op(ok_response(obj({"x": {"type": "integer"}})))})
        head = doc({"/a": get_op(ok_response(obj({"x": {"type": "string"}})))})
        self.assertRules(base, head, "response-type-changed")

    def test_response_gains_null_is_breaking_but_losing_null_is_not(self):
        nullable = doc({"/a": get_op(ok_response(obj({"x": {"type": ["string", "null"]}})))})
        plain = doc({"/a": get_op(ok_response(obj({"x": {"type": "string"}})))})
        self.assertRules(plain, nullable, "response-type-changed")
        self.assertClean(nullable, plain)

    def test_request_type_widening_is_ok_narrowing_is_breaking(self):
        integer = doc({"/a": post_op(obj({"x": {"type": "integer"}}))})
        number = doc({"/a": post_op(obj({"x": {"type": "number"}}))})
        self.assertClean(integer, number)
        self.assertRules(number, integer, "request-type-changed")

    def test_format_changed(self):
        base = doc({"/a": get_op(ok_response(obj({"x": {"type": "integer", "format": "int32"}})))})
        head = doc({"/a": get_op(ok_response(obj({"x": {"type": "integer", "format": "int64"}})))})
        self.assertRules(base, head, "response-format-changed")

    def test_request_format_added_is_breaking(self):
        base = doc({"/a": post_op(obj({"x": {"type": "string"}}))})
        head = doc({"/a": post_op(obj({"x": {"type": "string", "format": "date"}}))})
        self.assertRules(base, head, "request-format-changed")

    def test_request_enum_value_removed(self):
        base = doc({"/a": post_op(obj({"s": {"type": "string", "enum": ["A", "B"]}}))})
        head = doc({"/a": post_op(obj({"s": {"type": "string", "enum": ["A"]}}))})
        self.assertEqual(ids(self.compare(base, head)),
                         ['request-enum-value-removed:POST /a 请求体 application/json.s enum:"B"'])

    def test_request_enum_value_added_is_not_breaking(self):
        base = doc({"/a": post_op(obj({"s": {"type": "string", "enum": ["A"]}}))})
        head = doc({"/a": post_op(obj({"s": {"type": "string", "enum": ["A", "B"]}}))})
        self.assertClean(base, head)

    def test_response_enum_value_added_or_removed_is_reported(self):
        two = doc({"/a": get_op(ok_response(obj({"s": {"type": "string", "enum": ["A", "B"]}})))})
        one = doc({"/a": get_op(ok_response(obj({"s": {"type": "string", "enum": ["A"]}})))})
        self.assertRules(one, two, "response-enum-value-added")
        self.assertRules(two, one, "response-enum-value-removed")

    def test_enum_constraint_added_to_request(self):
        base = doc({"/a": post_op(obj({"s": {"type": "string"}}))})
        head = doc({"/a": post_op(obj({"s": {"type": "string", "enum": ["A"]}}))})
        self.assertRules(base, head, "request-enum-restricted")

    def test_request_constraint_tightened(self):
        base = doc({"/a": post_op(obj({"n": {"type": "integer", "minimum": 0, "maximum": 100}}))})
        looser = doc({"/a": post_op(obj({"n": {"type": "integer", "minimum": -5}}))})
        tighter = doc({"/a": post_op(obj({"n": {"type": "integer", "minimum": 1, "maximum": 100}}))})
        self.assertClean(base, looser)
        self.assertRules(base, tighter, "request-constraint-changed")

    def test_response_constraint_loosened(self):
        base = doc({"/a": get_op(ok_response(obj({"n": {"type": "string", "maxLength": 10}})))})
        head = doc({"/a": get_op(ok_response(obj({"n": {"type": "string"}})))})
        self.assertRules(base, head, "response-constraint-changed")
        self.assertClean(head, base)

    # ------------------------------------------------------------ 请求参数与请求体

    def param(self, name, required=False, loc="query", schema=None):
        return {"name": name, "in": loc, "required": required, "schema": schema or {"type": "string"}}

    def test_parameter_removed(self):
        base = doc({"/a": get_op(parameters=[self.param("q"), self.param("p")])})
        head = doc({"/a": get_op(parameters=[self.param("q")])})
        self.assertEqual(ids(self.compare(base, head)), ["request-parameter-removed:GET /a query:p"])

    def test_parameter_became_required(self):
        base = doc({"/a": get_op(parameters=[self.param("q")])})
        head = doc({"/a": get_op(parameters=[self.param("q", required=True)])})
        self.assertRules(base, head, "request-parameter-became-required")

    def test_required_parameter_added_but_optional_added_is_fine(self):
        base = doc({"/a": get_op(parameters=[])})
        self.assertRules(base, doc({"/a": get_op(parameters=[self.param("q", required=True)])}),
                         "request-parameter-added-required")
        self.assertClean(base, doc({"/a": get_op(parameters=[self.param("q")])}))

    def test_parameter_type_changed(self):
        base = doc({"/a": get_op(parameters=[self.param("n", schema={"type": "integer"})])})
        head = doc({"/a": get_op(parameters=[self.param("n", schema={"type": "string"})])})
        self.assertRules(base, head, "request-type-changed")

    def test_path_level_and_component_parameters_are_resolved(self):
        base = doc({"/a": {**get_op(), "parameters": [{"$ref": "#/components/parameters/P"}]}})
        base["components"]["parameters"] = {"P": self.param("id", True, "path")}
        head = copy.deepcopy(base)
        del head["paths"]["/a"]["parameters"]
        self.assertEqual(ids(self.compare(base, head)), ["request-parameter-removed:GET /a path:id"])

    def test_request_property_became_required(self):
        base = doc({"/a": post_op(obj({"x": {"type": "string"}}))})
        head = doc({"/a": post_op(obj({"x": {"type": "string"}}, ["x"]))})
        self.assertRules(base, head, "request-property-became-required")

    def test_request_required_property_added(self):
        base = doc({"/a": post_op(obj({"x": {"type": "string"}}))})
        head = doc({"/a": post_op(obj({"x": {"type": "string"}, "y": {"type": "string"}}, ["y"]))})
        self.assertRules(base, head, "request-required-property-added")

    def test_request_optional_property_added_is_not_breaking(self):
        base = doc({"/a": post_op(obj({"x": {"type": "string"}}))})
        head = doc({"/a": post_op(obj({"x": {"type": "string"}, "y": {"type": "string"}}))})
        self.assertClean(base, head)

    def test_request_property_became_optional_is_not_breaking(self):
        base = doc({"/a": post_op(obj({"x": {"type": "string"}}, ["x"]))})
        head = doc({"/a": post_op(obj({"x": {"type": "string"}}))})
        self.assertClean(base, head)

    def test_request_property_removed(self):
        base = doc({"/a": post_op(obj({"x": {"type": "string"}, "y": {"type": "string"}}))})
        head = doc({"/a": post_op(obj({"x": {"type": "string"}}))})
        self.assertRules(base, head, "request-property-removed")

    def test_request_body_removed_and_required_added(self):
        with_body = doc({"/a": post_op(obj({"x": {"type": "string"}}))})
        without = doc({"/a": {"post": {"responses": ok_response({"type": "object"})}}})
        self.assertRules(with_body, without, "request-body-removed")
        self.assertRules(without, with_body, "request-body-added-required")
        self.assertClean(without, doc({"/a": post_op(obj({"x": {"type": "string"}}), required=False)}))

    def test_request_body_became_required(self):
        base = doc({"/a": post_op(obj({}), required=False)})
        head = doc({"/a": post_op(obj({}), required=True)})
        self.assertRules(base, head, "request-body-became-required")

    def test_request_additional_properties_forbidden(self):
        base = doc({"/a": post_op(obj({"x": {"type": "string"}}))})
        head = doc({"/a": post_op(dict(obj({"x": {"type": "string"}}), additionalProperties=False))})
        self.assertRules(base, head, "request-additional-properties-forbidden")

    # ------------------------------------------------------------ 组合关键字

    def test_allof_equals_inline(self):
        parts = {"A": obj({"x": {"type": "string"}}), "B": obj({"y": {"type": "string"}})}
        merged = obj({"x": {"type": "string"}, "y": {"type": "string"}})
        via_allof = doc({"/a": get_op(ok_response({"allOf": [{"$ref": "#/components/schemas/A"},
                                                             {"$ref": "#/components/schemas/B"}]}))}, parts)
        inline = doc({"/a": get_op(ok_response(merged))})
        self.assertClean(via_allof, inline)

    def test_allof_flattening_does_not_mutate_the_document(self):
        parent = {"type": "object", "properties": {"own": {"type": "string"}},
                  "allOf": [{"type": "object", "properties": {"extra": {"type": "string"}}}]}
        d = doc({"/a": get_op(ok_response(parent))})
        snapshot = copy.deepcopy(d)
        self.compare(d, d)
        self.assertEqual(d, snapshot)

    def test_oneof_branch_removed_in_request_and_added_in_response(self):
        a, b = obj({"a": {"type": "string"}}), obj({"b": {"type": "string"}})
        two = doc({"/a": post_op({"oneOf": [a, b]}, responses=ok_response({"oneOf": [a, b]}))})
        one = doc({"/a": post_op({"oneOf": [a]}, responses=ok_response({"oneOf": [a]}))})
        self.assertRules(two, one, "request-variant-removed")
        self.assertRules(one, two, "response-variant-added")

    def test_composition_appearing_needs_a_human(self):
        base = doc({"/a": get_op(ok_response(obj({})))})
        head = doc({"/a": get_op(ok_response({"oneOf": [obj({})]}))})
        self.assertIn("response-composition-changed", rules(self.compare(base, head)))

    def test_unknown_keyword_change_is_reported(self):
        base = doc({"/a": get_op(ok_response({"type": "array", "items": {}, "uniqueItems": False}))})
        head = doc({"/a": get_op(ok_response({"type": "array", "items": {}, "uniqueItems": True}))})
        self.assertRules(base, head, "response-keyword-changed")

    def test_description_and_example_changes_are_ignored(self):
        base = doc({"/a": get_op(ok_response(obj({"x": {"type": "string", "description": "a", "example": "1"}})))})
        head = doc({"/a": get_op(ok_response(obj({"x": {"type": "string", "description": "b", "example": "2",
                                                      "default": "z", "deprecated": True}})))})
        self.assertClean(base, head)

    # ------------------------------------------------------------ $ref

    def test_unresolvable_ref_is_an_error_not_skipped(self):
        base = doc({"/a": get_op(ok_response({"$ref": "#/components/schemas/Missing"}))})
        head = copy.deepcopy(base)
        with self.assertRaises(cac.ContractError):
            self.compare(base, head)

    def test_external_ref_is_an_error(self):
        base = doc({"/a": get_op(ok_response({"$ref": "other.yaml#/X"}))})
        with self.assertRaises(cac.ContractError):
            self.compare(base, copy.deepcopy(base))

    def test_ref_with_escaped_pointer(self):
        schemas = {"A/B": obj({"x": {"type": "string"}})}
        d = doc({"/a": get_op(ok_response({"$ref": "#/components/schemas/A~1B"}))}, schemas)
        self.assertClean(d, copy.deepcopy(d))

    # ------------------------------------------------------------ 安全

    BEARER = {"bearerAuth": {"type": "http", "scheme": "bearer"}}

    def test_security_scheme_removed_and_changed(self):
        two = {**self.BEARER, "serviceToken": {"type": "apiKey", "in": "header", "name": "X-T"}}
        self.assertRules(doc(schemes=two), doc(schemes=self.BEARER), "security-scheme-removed")
        changed = {**self.BEARER, "serviceToken": {"type": "apiKey", "in": "header", "name": "X-Other"}}
        self.assertRules(doc(schemes=two), doc(schemes=changed), "security-scheme-changed")

    def test_global_security_changed_reported_once(self):
        paths = {"/a": get_op(), "/b": get_op()}
        base = doc(paths, security=[{"bearerAuth": []}], schemes=self.BEARER)
        head = doc(paths, security=[{"bearerAuth": []}, {}], schemes=self.BEARER)
        found = self.compare(base, head)
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].id.startswith("security-global-changed:global "))
        self.assertIn("放宽", found[0].message)

    def test_operation_security_relaxed_or_tightened(self):
        base = doc({"/a": get_op(security=[{"bearerAuth": []}])}, schemes=self.BEARER)
        relaxed = doc({"/a": get_op(security=[])}, schemes=self.BEARER)
        found = self.compare(base, relaxed)
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].id.startswith("security-operation-changed:GET /a "))
        self.assertIn("放宽", found[0].message)
        found = self.compare(relaxed, base)
        self.assertIn("收紧", found[0].message)

    def test_no_security_and_empty_security_are_the_same(self):
        # 没写 security、`security: []`、`security: [{}]` 在 OpenAPI 里都是不需要认证
        bare = doc({"/a": get_op()}, schemes=self.BEARER)
        for variant in ([], [{}]):
            with self.subTest(op=variant):
                self.assertClean(bare, doc({"/a": get_op(security=variant)}, schemes=self.BEARER))
                self.assertClean(doc({"/a": get_op(security=variant)}, schemes=self.BEARER), bare)
            with self.subTest(global_=variant):
                self.assertClean(bare, doc({"/a": get_op()}, security=variant, schemes=self.BEARER))
        # 可选认证（bearer 或匿名）和纯匿名不同
        optional = doc({"/a": get_op(security=[{"bearerAuth": []}, {}])}, schemes=self.BEARER)
        self.assertRules(bare, optional, "security-operation-changed")

    def test_operation_inheriting_global_in_both_is_not_reported_twice(self):
        base = doc({"/a": get_op()}, security=[{"bearerAuth": []}], schemes=self.BEARER)
        head = doc({"/a": get_op()}, security=[{"bearerAuth": ["x"]}], schemes=self.BEARER)
        self.assertEqual(rules(self.compare(base, head)), ["security-global-changed"])

    def test_operation_security_same_as_global_is_clean(self):
        base = doc({"/a": get_op()}, security=[{"bearerAuth": []}], schemes=self.BEARER)
        head = doc({"/a": get_op(security=[{"bearerAuth": []}])}, security=[{"bearerAuth": []}], schemes=self.BEARER)
        self.assertClean(base, head)


class FileLevelTest(unittest.TestCase):
    """文件、确认文件和命令行。"""

    BASE = """openapi: 3.1.0
info: {title: t, version: '1'}
paths:
  /a:
    get:
      responses:
        '200':
          description: OK
          content:
            application/json:
              schema:
                type: object
                properties:
                  x: {type: string}
                  y: {type: string}
  /b:
    get:
      responses:
        '200': {description: OK}
"""
    HEAD_BREAKING = BASE.replace("                  y: {type: string}\n", "")  # 删除响应属性 y
    HEAD_COMPATIBLE = BASE + """  /c:
    get:
      responses:
        '200': {description: OK}
"""
    BREAK_ID = "response-property-removed:GET /a 响应 200 application/json.y"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.base = self.dir / "base"
        self.head = self.dir / "head"
        self.base.mkdir()
        self.head.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, directory: Path, name: str, text: str) -> None:
        (directory / name).write_text(text, encoding="utf-8")

    def ack_text(self, ident=None, **overrides) -> str:
        entry = {"file": "openapi.yaml", "id": ident or self.BREAK_ID, "reason": "前端已在同一版本下线 y 字段",
                 "approver": "umiwwei", "date": "2026-11-13", **overrides}
        return "".join(("- " if i == 0 else "  ") + f"{k}: {v!r}\n" for i, (k, v) in enumerate(entry.items()))

    def run_cli(self) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cac.main(["--base-dir", str(self.base), "--head-dir", str(self.head)])
        return code, out.getvalue(), err.getvalue()

    def test_compatible_change_passes(self):
        self.write(self.base, "openapi.yaml", self.BASE)
        self.write(self.head, "openapi.yaml", self.HEAD_COMPATIBLE)
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertIn("没有破坏性变更", out)

    def test_breaking_change_fails_with_clear_output(self):
        self.write(self.base, "openapi.yaml", self.BASE)
        self.write(self.head, "openapi.yaml", self.HEAD_BREAKING)
        code, out, _ = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("[破坏性] openapi.yaml", out)
        self.assertIn(self.BREAK_ID, out)
        self.assertIn("属性 y 被删除", out)

    def test_ack_lets_it_pass(self):
        self.write(self.base, "openapi.yaml", self.BASE)
        self.write(self.head, "openapi.yaml", self.HEAD_BREAKING)
        self.write(self.head, cac.ACK_NAME, self.ack_text())
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertIn("[已确认] openapi.yaml", out)
        self.assertIn("umiwwei", out)

    def test_ack_for_other_file_or_other_id_does_not_count(self):
        self.write(self.base, "openapi.yaml", self.BASE)
        self.write(self.head, "openapi.yaml", self.HEAD_BREAKING)
        self.write(self.head, cac.ACK_NAME, self.ack_text(file="agent-internal-v1.yaml") + self.ack_text("path-removed:/zzz"))
        code, out, _ = self.run_cli()
        self.assertEqual(code, 1)
        self.assertEqual(out.count("[警告]"), 2)  # 两条确认都是多余的

    def test_stale_ack_warns_but_passes(self):
        self.write(self.base, "openapi.yaml", self.BASE)
        self.write(self.head, "openapi.yaml", self.HEAD_COMPATIBLE)
        self.write(self.head, cac.ACK_NAME, self.ack_text())
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertIn("[警告]", out)
        self.assertIn(self.BREAK_ID, out)

    def test_empty_ack_list_is_valid(self):
        self.write(self.base, "openapi.yaml", self.BASE)
        self.write(self.head, "openapi.yaml", self.BASE)
        self.write(self.head, cac.ACK_NAME, "# 注释\n[]\n")
        self.assertEqual(self.run_cli()[0], 0)

    def test_malformed_ack_is_an_error(self):
        self.write(self.base, "openapi.yaml", self.BASE)
        self.write(self.head, "openapi.yaml", self.BASE)
        bad_cases = {
            "缺字段": "- file: openapi.yaml\n  id: x\n",
            "空原因": self.ack_text(reason=" "),
            "日期格式": self.ack_text(date="13/11/2026"),
            "不是列表": "file: openapi.yaml\n",
            "重复": self.ack_text() + self.ack_text(),
            "多余字段": self.ack_text() + "  extra: 1\n",
        }
        for label, text in bad_cases.items():
            with self.subTest(label):
                self.write(self.head, cac.ACK_NAME, text)
                code, _, err = self.run_cli()
                self.assertEqual(code, 2, err)

    def test_unquoted_yaml_date_is_accepted(self):
        self.write(self.base, "openapi.yaml", self.BASE)
        self.write(self.head, "openapi.yaml", self.HEAD_BREAKING)
        text = (f"- file: openapi.yaml\n  id: {self.BREAK_ID}\n  reason: 下线\n  approver: me\n  date: 2026-11-13\n")
        self.write(self.head, cac.ACK_NAME, text)
        self.assertEqual(self.run_cli()[0], 0)

    def test_new_contract_file_is_not_checked_and_deleted_one_is_breaking(self):
        self.write(self.base, "openapi.yaml", self.BASE)
        self.write(self.head, "openapi.yaml", self.BASE)
        self.write(self.head, "agent-public-v1.yaml", self.BASE)
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertIn("agent-public-v1.yaml：base 上没有", out)
        self.write(self.base, "old-v1.yaml", self.BASE)
        code, out, _ = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("contract-removed:old-v1.yaml", out)

    def test_ack_file_is_not_treated_as_a_contract(self):
        self.write(self.base, "openapi.yaml", self.BASE)
        self.write(self.base, cac.ACK_NAME, "[]\n")
        self.write(self.head, "openapi.yaml", self.BASE)
        self.write(self.head, cac.ACK_NAME, "[]\n")
        self.assertEqual(self.run_cli()[0], 0)

    def test_invalid_inputs_exit_2(self):
        self.write(self.base, "openapi.yaml", self.BASE)
        self.write(self.head, "openapi.yaml", "paths: [unclosed\n")
        self.assertEqual(self.run_cli()[0], 2)
        self.write(self.head, "openapi.yaml", "just: a mapping\n")
        self.assertEqual(self.run_cli()[0], 2)


class GitModeTest(unittest.TestCase):
    """CI 里实际走的路径：--base-ref，取 base 和 HEAD 的分叉点，head 读工作区。用临时 git 仓库测。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        self.git("init", "-q", "-b", "main")
        (self.repo / "docs/api").mkdir(parents=True)
        self.write("openapi.yaml", FileLevelTest.BASE)
        self.commit("初始")

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                               "-c", "commit.gpgsign=false", *args],
                              check=True, capture_output=True, text=True).stdout

    def write(self, name: str, text: str) -> None:
        (self.repo / "docs/api" / name).write_text(text, encoding="utf-8")

    def commit(self, message: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def run_cli(self, ref="main") -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cac.main(["--repo", str(self.repo), "--base-ref", ref])
        return code, out.getvalue(), err.getvalue()

    def test_committed_breaking_change_on_a_branch_is_detected(self):
        self.git("switch", "-q", "-c", "feature")
        self.write("openapi.yaml", FileLevelTest.HEAD_BREAKING)
        self.commit("删除属性")
        code, out, _ = self.run_cli()
        self.assertEqual(code, 1, out)
        self.assertIn(FileLevelTest.BREAK_ID, out)

    def test_uncommitted_working_tree_change_is_detected(self):
        self.write("openapi.yaml", FileLevelTest.HEAD_BREAKING)
        code, out, _ = self.run_cli("HEAD")
        self.assertEqual(code, 1, out)

    def test_ack_in_working_tree_lets_it_pass(self):
        self.git("switch", "-q", "-c", "feature")
        self.write("openapi.yaml", FileLevelTest.HEAD_BREAKING)
        self.write(cac.ACK_NAME, f"- file: openapi.yaml\n  id: {FileLevelTest.BREAK_ID}\n  reason: 演示\n"
                                 "  approver: me\n  date: 2026-11-13\n")
        self.commit("删除属性并确认")
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertIn("[已确认]", out)

    def test_base_is_the_merge_base_so_new_main_endpoints_are_not_flagged(self):
        self.git("switch", "-q", "-c", "feature")
        self.git("switch", "-q", "main")
        self.write("openapi.yaml", FileLevelTest.HEAD_COMPATIBLE)  # main 之后新增了 /c
        self.commit("main 新增 /c")
        self.git("switch", "-q", "feature")  # feature 还没合并 main，自己没有 /c
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)

    def test_new_contract_file_is_skipped_and_ack_file_is_not_a_contract(self):
        self.git("switch", "-q", "-c", "feature")
        self.write("agent-public-v1.yaml", FileLevelTest.BASE)
        self.write(cac.ACK_NAME, "[]\n")
        self.commit("新增契约")
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertIn("agent-public-v1.yaml：base 上没有", out)

    def test_deleted_contract_file_is_breaking(self):
        self.git("switch", "-q", "-c", "feature")
        (self.repo / "docs/api/openapi.yaml").unlink()
        self.commit("删除契约")
        code, out, _ = self.run_cli()
        self.assertEqual(code, 1, out)
        self.assertIn("contract-removed:openapi.yaml", out)

    def test_unknown_ref_is_an_input_error(self):
        code, _, err = self.run_cli("no-such-branch")
        self.assertEqual(code, 2)
        self.assertIn("merge-base", err)


if __name__ == "__main__":
    unittest.main()
