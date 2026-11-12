"""从持久事件导出待人工审核的评测草稿，不自动加入用例集或调用模型。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import psycopg


def export(user_id: int, task_id: str, output: Path, *, include_tool_results: bool = False) -> None:
    root = Path(__file__).resolve().parents[2]
    if output.resolve().is_relative_to(root):
        raise ValueError("线上对话草稿必须写到仓库外的私有临时目录")
    url = os.environ.get("AGENT_AUDIT_DB_URL")
    if not url:
        raise ValueError("需要配置只读审计账号的 AGENT_AUDIT_DB_URL")
    with psycopg.connect(url, options="-c default_transaction_read_only=on", connect_timeout=5) as conn:
        rows = conn.execute("select e.kind,e.source,e.payload from agent_runtime.turn_event e "
                            "join agent_runtime.task_projection t using(task_id) "
                            "where t.user_id=%s and t.task_id=%s and e.expires_at>now() "
                            "and t.expires_at>now() order by e.seq",
                            (user_id, task_id)).fetchall()
    if not rows:
        raise ValueError("该用户名下没有尚在保留期内的这轮记录")
    user = next((payload["text"] for kind, source, payload in rows if kind == "user.message"), None)
    events = [{"kind": kind, "source": source, "payload": payload}
              for kind, source, payload in rows if kind != "stream.event"
              and (kind != "tool.result" or include_tool_results)]
    draft = {"status": "needs_human_review", "task_id": task_id,
             "required_review": ["脱敏用户内容与参数", "重建业务 fixture", "人工标注期望结果与断言"],
             "case_draft": {"id": f"online-{task_id[:12]}", "suite": "tools", "turns": [{"user": user}]},
             "events": events}
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        json.dump(draft, stream, ensure_ascii=False, indent=2)


def run(args) -> int:
    try:
        export(args.user_id, args.task_id, Path(args.out), include_tool_results=args.include_tool_results)
    except (ValueError, OSError, psycopg.Error) as exc:
        print(f"评测草稿导出失败：{type(exc).__name__}（请检查只读账号、归属、保留期和仓库外输出路径）")
        return 1
    print("已导出私有评测草稿，审核和补齐 fixture 前不能作为用例运行")
    return 0
