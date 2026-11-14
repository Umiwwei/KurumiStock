#!/usr/bin/env python3
"""检查 docs/api/ 下的接口契约相对 base 有没有破坏性变更。流程见 docs/development.md「接口文档」。

    uv run --with pyyaml==6.0.3 python3 scripts/check_api_compat.py                   # 和 merge-base(origin/main, HEAD) 比
    uv run --with pyyaml==6.0.3 python3 scripts/check_api_compat.py --base-ref origin/main
    uv run --with pyyaml==6.0.3 python3 scripts/check_api_compat.py --base-dir old/ --head-dir new/

按目录遍历 docs/api/ 下所有 .yaml 契约（确认文件 breaking-changes-ack.yaml 除外）：
  - base 上不存在的文件视为新增，不检查；
  - head 里没有、base 里有的契约文件算破坏性变更。
发现破坏性变更时，只有在 docs/api/breaking-changes-ack.yaml 里逐条确认（契约文件、变更 ID、原因、确认人、日期）才能通过；
没有一键放行的命令行开关。确认文件里有、但这次已经检测不到的条目只警告（合并后应当删掉）。

退出码：0 通过；1 有未确认的破坏性变更；2 输入有问题（YAML 解析失败、$ref 解析不了、确认文件格式不对、git 出错）。

依赖：Python 3.10+ 和 PyYAML（CI 里固定为 6.0.3，和 agent/uv.lock 一致）。比较逻辑本身只用标准库，
PyYAML 只在读 YAML 文件时才导入。

方向：请求（客户端发给服务端）和响应（服务端返回给客户端）的兼容规则相反。
  请求侧：服务端接受的范围变窄才算破坏（类型/枚举变窄、新增必填、约束收紧、删除参数或属性）；
  响应侧：客户端能依赖的东西变了才算破坏（删除状态码/属性、属性变可选、类型变宽、枚举增删取值、约束放松）。
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
API_DIR = "docs/api"
ACK_NAME = "breaking-changes-ack.yaml"
HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")

REQ, RESP = "request", "response"


class ContractError(Exception):
    """输入有问题（不是兼容性问题）：解析失败、$ref 解析不了、确认文件格式不对等。"""


@dataclass(frozen=True)
class Finding:
    rule: str  # 规则名，如 response-property-removed
    key: str  # 稳定的位置标识，不含操作信息以外的易变内容
    where: str  # 给人看的位置
    message: str  # 为什么算破坏性

    @property
    def id(self) -> str:
        return f"{self.rule}:{self.key}"


# ---------------------------------------------------------------- $ref 解析


def _unescape(token: str) -> str:
    from urllib.parse import unquote

    return unquote(token).replace("~1", "/").replace("~0", "~")


def resolve(doc: dict, node: Any) -> tuple[str | None, Any]:
    """沿着 $ref 链解析到真正的对象。返回 (最先遇到的 $ref 字符串或 None, 解析后的对象)。

    只支持本文件内的引用（#/...）；外部引用和找不到的目标都报错，不跳过。
    $ref 旁边的兄弟字段（3.1 允许）覆盖到被引用对象上。
    """
    first_ref: str | None = None
    seen: set[str] = set()
    siblings: dict = {}
    while isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#/"):
            raise ContractError(f"不支持的 $ref（只支持本文件内的 #/ 引用）：{ref!r}")
        if ref in seen:
            raise ContractError(f"$ref 循环引用：{ref}")
        seen.add(ref)
        if first_ref is None:
            first_ref = ref
        siblings = {**{k: v for k, v in node.items() if k != "$ref"}, **siblings}
        target: Any = doc
        for token in ref[2:].split("/"):
            token = _unescape(token)
            if isinstance(target, dict) and token in target:
                target = target[token]
            elif isinstance(target, list) and token.isdigit() and int(token) < len(target):
                target = target[int(token)]
            else:
                raise ContractError(f"$ref 解析不了：{ref}（找不到 {token!r}）")
        node = target
    if siblings and isinstance(node, dict):
        node = {**node, **siblings}
    return first_ref, node


# ---------------------------------------------------------------- Schema 比较

# 比较时直接忽略的关键字：不影响请求/响应能不能互通
IGNORED = {
    "description", "title", "example", "examples", "default", "deprecated", "externalDocs", "xml",
    "discriminator", "readOnly", "writeOnly", "$comment", "$id", "$schema", "contentEncoding",
}
# 下面专门处理的关键字，其余未识别的关键字用「前后不相等就报告」兜底
HANDLED = {
    "type", "nullable", "format", "enum", "const", "properties", "required", "additionalProperties",
    "items", "allOf", "oneOf", "anyOf",
    "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minLength", "maxLength", "pattern",
    "minItems", "maxItems", "minProperties", "maxProperties",
}
MIN_KEYS = ("minimum", "exclusiveMinimum", "minLength", "minItems", "minProperties")
MAX_KEYS = ("maximum", "exclusiveMaximum", "maxLength", "maxItems", "maxProperties")


def _as_schema(s: Any) -> Any:
    if s is True:
        return {}
    if s is False:
        return {"not": {}}
    return s if s is not None else {}


def _flatten_allof(doc: dict, s: dict) -> dict:
    """把 allOf 摊平成一个 schema：properties 合并、required 取并集，其余字段先到先得。"""
    if not isinstance(s, dict) or "allOf" not in s:
        return s
    merged: dict = {k: v for k, v in s.items() if k != "allOf"}
    for member in s["allOf"]:
        _, m = resolve(doc, member)
        m = _flatten_allof(doc, _as_schema(m))
        for k, v in m.items():
            if k == "properties":
                props = dict(merged.get("properties") or {})  # 复制一份，不改动原文档
                for name, sub in v.items():
                    props[name] = {"allOf": [props[name], sub]} if name in props else sub
                merged["properties"] = props
            elif k == "required":
                merged["required"] = list(dict.fromkeys([*merged.get("required", []), *v]))
            else:
                merged.setdefault(k, v)
    return merged


def _types(s: dict) -> frozenset[str] | None:
    t = s.get("type")
    if t is None:
        return None
    result = {t} if isinstance(t, str) else set(t)
    if s.get("nullable") is True:
        result.add("null")
    return frozenset(result)


def _type_subset(a: frozenset[str], b: frozenset[str]) -> bool:
    return all(t in b or (t == "integer" and "number" in b) for t in a)


def _enum(s: dict) -> list | None:
    if "enum" in s and isinstance(s["enum"], list):
        return s["enum"]
    if "const" in s:
        return [s["const"]]
    return None


def _ev(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, sort_keys=True, default=str)


class SchemaDiff:
    """把 base 和 head 的两个 schema 按给定方向比较，返回破坏性变更列表。

    遇到 $ref 就把「位置」重置成引用名（#/components/schemas/X），同一对 (方向, 旧引用, 新引用) 只报一次，
    所以改一个公共 schema 只会产生一条变更，而不是每个用到它的接口各一条。
    """

    def __init__(self, base_doc: dict, head_doc: dict):
        self.base_doc = base_doc
        self.head_doc = head_doc
        self.memo: set[tuple[str, str, str]] = set()

    def compatible(self, b: Any, h: Any, d: str) -> bool:
        """在独立的备忘集里比较，没有任何破坏性变更就算兼容（用于 oneOf/anyOf 分支配对）。"""
        return not SchemaDiff(self.base_doc, self.head_doc).diff(b, h, d, "?", "", "?")

    def diff(self, b: Any, h: Any, d: str, anchor: str, rel: str, use: str) -> list[Finding]:
        bref, b = resolve(self.base_doc, b)
        href, h = resolve(self.head_doc, h)
        if bref and href:
            memo_key = (d, bref, href)
            if memo_key in self.memo:
                return []
            self.memo.add(memo_key)
        if bref or href:
            anchor, rel = (bref or href), ""
        b = _flatten_allof(self.base_doc, _as_schema(b))
        h = _flatten_allof(self.head_doc, _as_schema(h))
        out: list[Finding] = []
        who = "请求" if d == REQ else "响应"

        def add(rule: str, message: str, suffix: str = "", at: str | None = None) -> None:
            loc = anchor + (at if at is not None else rel)
            key = loc + (f" {suffix}" if suffix else "")
            out.append(Finding(f"{d}-{rule}", key, f"{use}，位置 {loc or '(根)'}", f"{who}侧：{message}"))

        self._composition(b, h, d, add, out, anchor, rel, use)
        self._type_format(b, h, d, add)
        self._enum_constraints(b, h, d, add)
        self._object(b, h, d, add, out, anchor, rel, use)
        if "items" in b or "items" in h:
            out += self.diff(b.get("items", {}), h.get("items", {}), d, anchor, rel + "[]", use)
        for k in sorted((set(b) | set(h)) - HANDLED - IGNORED):
            if b.get(k) != h.get(k):
                add("keyword-changed", f"关键字 {k} 改变，工具无法自动判断兼容性，需要人工确认",
                    f"{k} {_ev(b.get(k))}->{_ev(h.get(k))}")
        return out

    # -- oneOf / anyOf
    def _composition(self, b, h, d, add, out, anchor, rel, use):
        for kw in ("oneOf", "anyOf"):
            if kw in b and kw in h:
                bv, hv = b[kw], h[kw]
                if d == REQ:
                    for i, v in enumerate(bv):
                        if not any(self.compatible(v, w, d) for w in hv):
                            label = self._label(v, i)
                            add("variant-removed", f"{kw} 的分支 {label} 在新契约里找不到兼容的分支（服务端不再接受）",
                                f"{kw}[{label}]")
                else:
                    for j, w in enumerate(hv):
                        if not any(self.compatible(v, w, d) for v in bv):
                            label = self._label(w, j)
                            add("variant-added", f"{kw} 新增分支 {label}，客户端可能没有处理过这种返回值",
                                f"{kw}[{label}]")
            elif (kw in b) != (kw in h):
                add("composition-changed", f"{kw} 只在{'旧' if kw in b else '新'}契约里出现，结构改变，需要人工确认", kw)

    def _label(self, variant: Any, index: int) -> str:
        if isinstance(variant, dict) and isinstance(variant.get("$ref"), str):
            return variant["$ref"].rsplit("/", 1)[-1]
        return f"#{index + 1}"

    # -- type / format
    def _type_format(self, b, h, d, add):
        bt, ht = _types(b), _types(h)
        if bt != ht:
            if d == REQ:
                broken = ht is not None and (bt is None or not _type_subset(bt, ht))
                why = "服务端接受的类型变窄了"
            else:
                broken = bt is not None and (ht is None or not _type_subset(ht, bt))
                why = "客户端可能收到原来没有的类型"
            if broken:
                add("type-changed", f"type 从 {self._fmt_types(bt)} 改成 {self._fmt_types(ht)}，{why}",
                        f"type {self._fmt_types(bt)}->{self._fmt_types(ht)}")
        bf, hf = b.get("format"), h.get("format")
        if bf != hf:
            if bf is not None and hf is not None:
                add("format-changed", f"format 从 {bf} 改成 {hf}", f"format {bf}->{hf}")
            elif d == REQ and hf is not None:
                add("format-changed", f"新增 format: {hf}，服务端校验变严", f"format 无->{hf}")
            elif d == RESP and bf is not None:
                add("format-changed", f"format: {bf} 被删除，客户端失去了格式保证", f"format {bf}->无")

    @staticmethod
    def _fmt_types(t):
        return "(未限定)" if t is None else "|".join(sorted(t))

    # -- enum / 数值与长度约束 / pattern
    def _enum_constraints(self, b, h, d, add):
        be, he = _enum(b), _enum(h)
        if d == REQ:
            if he is not None and be is None:
                add("enum-restricted", f"新增 enum 约束 {_ev(he)}，服务端不再接受其他取值", "enum")
            elif he is not None and be is not None:
                for v in be:
                    if _ev(v) not in {_ev(x) for x in he}:
                        add("enum-value-removed", f"枚举值 {_ev(v)} 被删除，服务端不再接受", f"enum:{_ev(v)}")
        else:
            if be is not None and he is None:
                add("enum-removed", "enum 约束被移除，客户端可能收到未知取值", "enum")
            elif be is not None and he is not None:
                for v in be:
                    if _ev(v) not in {_ev(x) for x in he}:
                        add("enum-value-removed", f"枚举值 {_ev(v)} 被删除，依赖这个取值的客户端会受影响（响应不再返回它）",
                            f"enum:{_ev(v)}")
                for v in he:
                    if _ev(v) not in {_ev(x) for x in be}:
                        add("enum-value-added", f"新增枚举值 {_ev(v)}，客户端可能没有处理过", f"enum:{_ev(v)}")
        for keys, stricter in ((MIN_KEYS, lambda x, y: x > y), (MAX_KEYS, lambda x, y: x < y)):
            for k in keys:
                bv, hv = b.get(k), h.get(k)
                if bv == hv:
                    continue
                numeric = all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (bv, hv) if x is not None)
                if d == REQ:
                    # head 比 base 严格：新增，或数值更严
                    broken = hv is not None and (bv is None or not numeric or stricter(hv, bv))
                    why = "约束收紧，服务端会拒绝原来合法的请求"
                else:
                    broken = bv is not None and (hv is None or not numeric or stricter(bv, hv))
                    why = "约束放松，客户端可能收到原来不会出现的值"
                if broken:
                    add("constraint-changed", f"{k} 从 {_ev(bv) if bv is not None else '无'} 改成 "
                        f"{_ev(hv) if hv is not None else '无'}，{why}",
                        f"{k} {_ev(bv) if bv is not None else '无'}->{_ev(hv) if hv is not None else '无'}")
        bp, hp = b.get("pattern"), h.get("pattern")
        if bp != hp:
            if d == REQ and hp is not None:
                add("constraint-changed", f"pattern 从 {bp!r} 改成 {hp!r}，服务端校验变严", f"pattern {bp!r}->{hp!r}")
            elif d == RESP and bp is not None:
                add("constraint-changed", f"pattern 从 {bp!r} 改成 {hp!r}，客户端失去了格式保证", f"pattern {bp!r}->{hp!r}")

    # -- properties / required / additionalProperties
    def _object(self, b, h, d, add, out, anchor, rel, use):
        bprops = b.get("properties") or {}
        hprops = h.get("properties") or {}
        breq, hreq = set(b.get("required") or []), set(h.get("required") or [])
        for name in bprops:
            if name not in hprops:
                add("property-removed", f"属性 {name} 被删除", at=rel + f".{name}")
                continue
            out += self.diff(bprops[name], hprops[name], d, anchor, rel + f".{name}", use)
        if d == REQ:
            for name in sorted(hreq - breq):
                if name in bprops:
                    add("property-became-required", f"属性 {name} 变成必填，原来不带它的请求会被拒绝",
                        at=rel + f".{name}")
                else:
                    add("required-property-added", f"新增必填属性 {name}，原来的请求都不带它",
                        at=rel + f".{name}")
        else:
            for name in sorted(breq - hreq):
                if name in hprops:
                    add("property-became-optional", f"属性 {name} 不再必有，客户端可能收不到它",
                        at=rel + f".{name}")
        bap, hap = b.get("additionalProperties", True), h.get("additionalProperties", True)
        if d == REQ and hap is False and bap is not False:
            add("additional-properties-forbidden", "additionalProperties 改成 false，带额外属性的请求会被拒绝",
                at=rel + ".*")
        elif isinstance(bap, dict) and isinstance(hap, dict):
            out += self.diff(bap, hap, d, anchor, rel + ".*", use)
        elif d == REQ and isinstance(hap, dict) and bap is True:
            out += self.diff({}, hap, d, anchor, rel + ".*", use)
        elif d == RESP and isinstance(bap, dict) and hap is True:
            out += self.diff(bap, {}, d, anchor, rel + ".*", use)


# ---------------------------------------------------------------- 整份契约比较


def _op_label(method: str, path: str) -> str:
    return f"{method.upper()} {path}"


def _operations(doc: dict) -> dict[tuple[str, str], dict]:
    result = {}
    for path, item in (doc.get("paths") or {}).items():
        _, item = resolve(doc, item)
        for method in HTTP_METHODS:
            if method in item:
                result[(path, method)] = item
    return result


def _parameters(doc: dict, item: dict, op: dict) -> dict[tuple[str, str], dict]:
    merged: dict[tuple[str, str], dict] = {}
    for source in (item.get("parameters") or [], op.get("parameters") or []):
        for p in source:
            _, p = resolve(doc, p)
            merged[(p.get("in", "?"), p.get("name", "?"))] = p
    return merged


def _param_schema(p: dict) -> Any:
    if "schema" in p:
        return p["schema"]
    content = p.get("content") or {}
    for media in content.values():
        return (media or {}).get("schema", {})
    return {}


def _norm_security(sec: Any) -> frozenset:
    """安全要求归一化成「备选方案的集合」。没写、`[]`、`[{}]` 都是不需要认证，归一化成同一个值。"""
    result = frozenset(frozenset((name, tuple(sorted(scopes or []))) for name, scopes in req.items())
                       for req in (sec or []))
    return frozenset() if result == frozenset({frozenset()}) else result


def _fmt_security(sec: frozenset) -> str:
    if not sec:
        return "无需认证"
    alts = []
    for req in sorted(sec, key=lambda r: sorted(map(str, r))):
        alts.append("{}" if not req else " + ".join(f"{n}{list(s) if s else ''}" for n, s in sorted(req)))
    return " 或 ".join(f"({a})" if " + " in a else a for a in alts)


def _is_open(sec: frozenset) -> bool:
    return not sec or frozenset() in sec


class ContractDiff:
    def __init__(self, base: dict, head: dict):
        self.base, self.head = base, head
        self.schemas = SchemaDiff(base, head)
        self.findings: list[Finding] = []

    def run(self) -> list[Finding]:
        self._paths()
        self._security()
        return self.findings

    def add(self, rule: str, key: str, where: str, message: str) -> None:
        self.findings.append(Finding(rule, key, where, message))

    # -- paths / operations
    def _paths(self) -> None:
        bops, hops = _operations(self.base), _operations(self.head)
        bpaths, hpaths = self.base.get("paths") or {}, self.head.get("paths") or {}
        for path in bpaths:
            if path not in hpaths:
                self.add("path-removed", path, f"路径 {path}", "路径被删除，调用它的客户端会收到 404")
        for (path, method), bitem in bops.items():
            label = _op_label(method, path)
            if (path, method) not in hops:
                if path in hpaths:
                    self.add("operation-removed", label, label, "操作被删除（路径还在，但这个 HTTP 方法没了）")
                continue
            self._operation(path, method, bitem, hops[(path, method)])

    def _operation(self, path: str, method: str, bitem: dict, hitem: dict) -> None:
        label = _op_label(method, path)
        bop, hop = bitem[method], hitem[method]
        bid, hid = bop.get("operationId"), hop.get("operationId")
        if bid and bid != hid:
            self.add("operation-id-changed", f"{label} {bid}->{hid}", label,
                     f"operationId 从 {bid} 改成 {hid}：生成的客户端方法名和 Agent 工具名依赖它")
        self._parameters_diff(label, bitem, hitem, bop, hop)
        self._request_body(label, bop, hop)
        self._responses(label, bop, hop)
        self._operation_security(label, bop, hop)

    def _parameters_diff(self, label, bitem, hitem, bop, hop) -> None:
        bp = _parameters(self.base, bitem, bop)
        hp = _parameters(self.head, hitem, hop)
        for (loc, name), p in bp.items():
            pk = f"{loc}:{name}"
            if (loc, name) not in hp:
                self.add("request-parameter-removed", f"{label} {pk}", f"{label} 的参数 {pk}", "请求参数被删除")
                continue
            q = hp[(loc, name)]
            if not p.get("required", False) and q.get("required", False):
                self.add("request-parameter-became-required", f"{label} {pk}", f"{label} 的参数 {pk}",
                         "参数变成必填，原来不带它的请求会被拒绝")
            self.findings += self.schemas.diff(_param_schema(p), _param_schema(q), REQ,
                                               f"{label} 参数 {pk}", "", f"{label} 的参数 {pk}")
        for (loc, name), q in hp.items():
            if (loc, name) not in bp and q.get("required", False):
                pk = f"{loc}:{name}"
                self.add("request-parameter-added-required", f"{label} {pk}", f"{label} 的参数 {pk}",
                         "新增必填参数，原来的请求都不带它")

    def _request_body(self, label, bop, hop) -> None:
        bb = resolve(self.base, bop["requestBody"])[1] if "requestBody" in bop else None
        hb = resolve(self.head, hop["requestBody"])[1] if "requestBody" in hop else None
        if bb is None and hb is None:
            return
        if hb is None:
            self.add("request-body-removed", label, label, "请求体被删除")
            return
        if bb is None:
            if hb.get("required", False):
                self.add("request-body-added-required", label, label, "新增必填请求体，原来的请求都没有请求体")
            return
        if not bb.get("required", False) and hb.get("required", False):
            self.add("request-body-became-required", label, label, "请求体变成必填，原来不带请求体的请求会被拒绝")
        self._content(label, bb.get("content") or {}, hb.get("content") or {}, REQ, f"{label} 请求体", f"{label} 的请求体")

    def _content(self, label, bcontent, hcontent, d, anchor, use) -> None:
        who = "请求体" if d == REQ else "响应体"
        for media, bm in bcontent.items():
            if media not in hcontent:
                self.add(f"{d}-media-type-removed", f"{anchor} {media}", f"{use}（{media}）",
                         f"{'请求' if d == REQ else '响应'}侧：{who}的 {media} 被删除")
                continue
            self.findings += self.schemas.diff((bm or {}).get("schema", {}), (hcontent[media] or {}).get("schema", {}),
                                               d, f"{anchor} {media}", "", f"{use}（{media}）")

    def _responses(self, label, bop, hop) -> None:
        bres, hres = bop.get("responses") or {}, hop.get("responses") or {}
        bres = {str(k): v for k, v in bres.items()}
        hres = {str(k): v for k, v in hres.items()}
        for status, br in bres.items():
            if status not in hres:
                self.add("response-status-removed", f"{label} {status}", f"{label} 的 {status} 响应",
                         "响应状态码被删除，客户端对它的处理会失效")
                continue
            b = resolve(self.base, br)[1]
            h = resolve(self.head, hres[status])[1]
            self._content(label, b.get("content") or {}, h.get("content") or {}, RESP,
                          f"{label} 响应 {status}", f"{label} 的 {status} 响应")

    # -- security
    def _security(self) -> None:
        bs = (self.base.get("components") or {}).get("securitySchemes") or {}
        hs = (self.head.get("components") or {}).get("securitySchemes") or {}
        for name, scheme in bs.items():
            if name not in hs:
                self.add("security-scheme-removed", name, f"securitySchemes.{name}", "安全方案被删除，使用它的客户端无法再认证")
                continue
            fields = ("type", "scheme", "in", "name", "openIdConnectUrl", "flows")
            if any(scheme.get(f) != hs[name].get(f) for f in fields):
                summary = [_ev({f: sch.get(f) for f in fields if sch.get(f) is not None}) for sch in (scheme, hs[name])]
                self.add("security-scheme-changed", f"{name} {summary[0]}->{summary[1]}", f"securitySchemes.{name}",
                         "安全方案的认证方式改变（type/scheme/in/name/flows 之一），客户端的认证要跟着改")
        bg, hg = _norm_security(self.base.get("security")), _norm_security(self.head.get("security"))
        if bg != hg:
            self.add("security-global-changed", f"global {_fmt_security(bg)}->{_fmt_security(hg)}", "顶层 security",
                     f"全局安全要求改变：{_fmt_security(bg)} → {_fmt_security(hg)}（{self._direction(bg, hg)}，需要人判断）")

    @staticmethod
    def _direction(b, h) -> str:
        if _is_open(h) and not _is_open(b):
            return "放宽：原来要认证，现在可以匿名访问"
        if _is_open(b) and not _is_open(h):
            return "收紧：原来可以匿名访问，现在要认证"
        return "认证要求变了"

    def _operation_security(self, label, bop, hop) -> None:
        if "security" not in bop and "security" not in hop:
            return  # 两边都继承全局，全局改变已经单独报告
        b = _norm_security(bop["security"]) if "security" in bop else _norm_security(self.base.get("security"))
        h = _norm_security(hop["security"]) if "security" in hop else _norm_security(self.head.get("security"))
        if b != h:
            self.add("security-operation-changed", f"{label} {_fmt_security(b)}->{_fmt_security(h)}", label,
                     f"操作的安全要求改变：{_fmt_security(b)} → {_fmt_security(h)}（{self._direction(b, h)}，需要人判断）")


def compare_docs(base: dict, head: dict) -> list[Finding]:
    """比较两份已解析的 OpenAPI 文档，返回按 ID 排序、去重的破坏性变更。"""
    unique = {f.id: f for f in ContractDiff(base, head).run()}
    return [unique[k] for k in sorted(unique)]


# ---------------------------------------------------------------- 文件、确认文件、命令行


def parse_yaml(text: str, name: str) -> Any:
    try:
        import yaml
    except ImportError:
        raise ContractError("缺少 PyYAML：用 `uv run --with pyyaml==6.0.3 python3 scripts/check_api_compat.py` 运行，"
                            "或先 `pip install pyyaml==6.0.3`") from None
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    try:
        return yaml.load(text, Loader=loader)
    except yaml.YAMLError as e:
        raise ContractError(f"{name} 不是合法的 YAML：{e}") from None


def parse_contract(text: str, name: str) -> dict:
    doc = parse_yaml(text, name)
    if not isinstance(doc, dict) or "openapi" not in doc:
        raise ContractError(f"{name} 不是 OpenAPI 文档（顶层没有 openapi 字段）")
    return doc


def read_dir(directory: Path) -> dict[str, str]:
    if not directory.is_dir():
        raise ContractError(f"目录不存在：{directory}")
    return {p.name: p.read_text(encoding="utf-8")
            for p in sorted(directory.iterdir())
            if p.is_file() and p.suffix in (".yaml", ".yml") and p.name != ACK_NAME}


def _git(repo: Path, *args: str) -> str:
    try:
        return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout
    except subprocess.CalledProcessError as e:
        raise ContractError(f"git {' '.join(args)} 失败：{e.stderr.strip()}") from None
    except FileNotFoundError:
        raise ContractError("找不到 git 命令") from None


def read_git(ref: str, repo: Path = ROOT) -> tuple[dict[str, str], str]:
    """读 base 上 docs/api/ 下的契约；base 取 ref 和 HEAD 的分叉点，和 GitHub 上 PR 的 diff 一致。"""
    base_commit = _git(repo, "merge-base", ref, "HEAD").strip()
    names = _git(repo, "ls-tree", "--name-only", base_commit, f"{API_DIR}/").split()
    result = {}
    for full in names:
        name = full.rsplit("/", 1)[-1]
        if Path(name).suffix in (".yaml", ".yml") and name != ACK_NAME:
            result[name] = _git(repo, "show", f"{base_commit}:{full}")
    return result, base_commit


@dataclass(frozen=True)
class Ack:
    file: str
    id: str
    reason: str
    approver: str
    date: str


def load_acks(path: Path) -> list[Ack]:
    if not path.exists():
        return []
    data = parse_yaml(path.read_text(encoding="utf-8"), path.name)
    if data is None:
        return []
    if not isinstance(data, list):
        raise ContractError(f"{path.name} 顶层必须是列表（没有确认时写 []）")
    acks, seen = [], set()
    for i, entry in enumerate(data, 1):
        where = f"{path.name} 第 {i} 条"
        if not isinstance(entry, dict):
            raise ContractError(f"{where}不是键值对")
        required = {"file", "id", "reason", "approver", "date"}
        if set(entry) != required:
            raise ContractError(f"{where}的字段必须正好是 file、id、reason、approver、date，实际是 {sorted(map(str, entry))}")
        values = {}
        for k in required:
            v = entry[k]
            if isinstance(v, datetime.date):
                v = v.isoformat()
            if not isinstance(v, str) or not v.strip():
                raise ContractError(f"{where}的 {k} 必须是非空字符串")
            values[k] = v.strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", values["date"]):
            raise ContractError(f"{where}的 date 必须是 YYYY-MM-DD，实际是 {values['date']!r}")
        try:
            datetime.date.fromisoformat(values["date"])
        except ValueError:
            raise ContractError(f"{where}的 date 不是有效日期：{values['date']!r}") from None
        ack = Ack(**values)
        if (ack.file, ack.id) in seen:
            raise ContractError(f"{where}重复：{ack.file} 的 {ack.id} 已经确认过了")
        seen.add((ack.file, ack.id))
        acks.append(ack)
    return acks


def check(base_files: dict[str, str], head_files: dict[str, str], acks: list[Ack]) -> tuple[int, list[str]]:
    """返回 (退出码, 输出行)。"""
    lines: list[str] = []
    by_file: dict[str, list[Finding]] = {}
    for name in sorted(base_files):
        if name not in head_files:
            by_file[name] = [Finding("contract-removed", name, f"契约文件 {name}", "契约文件被删除或改名")]
            continue
        base = parse_contract(base_files[name], f"base 的 {name}")
        head = parse_contract(head_files[name], f"head 的 {name}")
        by_file[name] = compare_docs(base, head)
    for name in sorted(set(head_files) - set(base_files)):
        parse_contract(head_files[name], f"head 的 {name}")  # 新文件不比较，但要能解析
        lines.append(f"{name}：base 上没有，视为新增，不检查")

    acked = {(a.file, a.id): a for a in acks}
    seen: set[tuple[str, str]] = set()
    unacked = 0
    for name, findings in by_file.items():
        for f in findings:
            seen.add((name, f.id))
            ack = acked.get((name, f.id))
            if ack:
                lines.append(f"[已确认] {name}  {f.id}\n    位置：{f.where}\n    原因：{f.message}\n"
                             f"    确认：{ack.approver}（{ack.date}）{ack.reason}")
            else:
                unacked += 1
                lines.append(f"[破坏性] {name}  {f.id}\n    位置：{f.where}\n    原因：{f.message}")
    for (name, ident), ack in acked.items():
        if (name, ident) not in seen:
            lines.append(f"[警告] 确认文件里的条目已不对应任何破坏性变更，请删掉：{name}  {ident}（{ack.approver}，{ack.date}）")
    total = sum(len(v) for v in by_file.values())
    if unacked:
        lines.append(f"\n失败：{unacked} 处破坏性变更没有确认（共 {total} 处）。确认方式见 docs/development.md「接口文档」："
                     f"在 {API_DIR}/{ACK_NAME} 里逐条写明原因、确认人、日期。")
        return 1, lines
    lines.append(f"\n通过：{len(by_file)} 个契约文件已检查，破坏性变更 {total} 处，全部已确认。" if total else
                 f"\n通过：{len(by_file)} 个契约文件已检查，没有破坏性变更。")
    return 0, lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="检查 docs/api/ 的接口契约相对 base 有没有破坏性变更")
    ap.add_argument("--base-ref", default="origin/main", help="git 里的 base（默认 origin/main；取它和 HEAD 的分叉点）")
    ap.add_argument("--base-dir", type=Path, help="不用 git，直接比较这个目录里的契约（测试用，和 --base-ref 二选一）")
    ap.add_argument("--repo", type=Path, default=ROOT, help="git 仓库根目录（默认是本脚本所在的仓库；测试用）")
    ap.add_argument("--head-dir", type=Path, help="新契约所在目录（默认 <仓库>/docs/api）")
    ap.add_argument("--ack", type=Path, help=f"确认文件（默认 head 目录下的 {ACK_NAME}）")
    args = ap.parse_args(argv)
    head_dir = args.head_dir or args.repo / API_DIR
    try:
        if args.base_dir:
            base_files, base_desc = read_dir(args.base_dir), str(args.base_dir)
        else:
            base_files, commit = read_git(args.base_ref, args.repo)
            base_desc = f"{args.base_ref}（分叉点 {commit[:10]}）"
        head_files = read_dir(head_dir)
        acks = load_acks(args.ack or head_dir / ACK_NAME)
        print(f"base：{base_desc}\nhead：{head_dir}\n")
        code, lines = check(base_files, head_files, acks)
    except ContractError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
