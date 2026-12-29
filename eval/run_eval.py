"""shopkeeper-agent 问数评测 runner（10 题端到端）

用法（后端 `uv run fastapi dev main.py` 已在 8000 端口运行时）：
    python eval/run_eval.py
    python eval/run_eval.py --base-url http://127.0.0.1:8000 --timeout 300

判分口径：
- 只看 /api/query 最后一条 type=result 的 data（SQL 查询结果），不看模型文字。
- 每一行当作「一组值」比较：忽略列名与列顺序，行内多个值按字符串排序后成 tuple。
  这样模型把列叫「销售总额」还是「销售额」都不影响判分。
- 数字统一四舍五入到 2 位小数（float('41099.50') == 41099.5）。
- 行集合（multiset）要完全相等：不能多行、少行或串行。
- 只评「结果对不对」，不评 SQL 写得漂不漂亮、不看中间步骤。
"""

import argparse
import json
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path


def ask(base_url: str, question: str, timeout: int) -> tuple[object, list[str]]:
    """POST /api/query 读 SSE，返回 (result_data, 步骤名列表)。"""
    body = json.dumps({"query": question}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        base_url.rstrip("/") + "/api/query",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    # 不走系统代理（Clash 会把 127.0.0.1 的请求转成 502）
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    result, steps = None, []
    with opener.open(req, timeout=timeout) as resp:
        for raw in resp:
            line = raw.decode("utf-8").strip()
            if not line.startswith("data:"):
                continue
            event = json.loads(line[5:].strip())
            if event.get("type") == "result":
                result = event.get("data")
            elif event.get("type") == "progress":
                if event.get("status") == "success":
                    steps.append(event.get("step", ""))
            elif event.get("type") == "error":
                raise RuntimeError(event.get("message", "unknown error"))
    if result is None:
        raise RuntimeError("SSE 结束但没收到 result 事件")
    return result, steps


def cell(value) -> str:
    """把单个单元格规整成可比较的字符串。

    等价写法归一：像 202501 这种「年份+月份」的 6 位整数按月份 1 处理
    （与问题里「1 月」的答案 1 等价）；其余数字统一四舍五入 2 位。
    """
    if isinstance(value, bool):
        return str(value)
    s = str(value).strip()
    try:
        num = float(s.replace(",", ""))
    except ValueError:
        return s
    digits = s.replace(",", "")
    if digits.isdigit() and len(digits) == 6 and 200001 <= num <= 299912:
        month = int(num) % 100
        if 1 <= month <= 12:
            num = float(month)
    return f"{round(num, 2):.2f}"


def signature(rows) -> Counter:
    """行集合的指纹：忽略列名/列顺序，行内值排序成 tuple。"""
    out = Counter()
    if rows is None:
        return out
    for row in rows:
        if isinstance(row, dict):
            values = row.values()
        else:
            values = row if isinstance(row, (list, tuple)) else [row]
        out[tuple(sorted(cell(v) for v in values))] += 1
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--dataset", default=str(Path(__file__).with_name("eval_set.jsonl")))
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--only", default="", help="只跑某个 id，如 Q03")
    args = parser.parse_args()

    cases = [json.loads(line) for line in Path(args.dataset).read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.only:
        cases = [c for c in cases if c["id"] == args.only]
    passed, total_time = 0, 0.0

    for case in cases:
        t0 = time.perf_counter()
        try:
            got, steps = ask(args.base_url, case["question"], args.timeout)
            ok = signature(got) == signature(case["expected"])
            detail = "" if ok else f"\n  expected: {case['expected']}\n  got:      {got}"
        except Exception as exc:  # noqa: BLE001 - 评测脚本要把失败打印出来继续跑下一题
            ok, got, steps, detail = False, None, [], f"\n  ERROR: {exc!r}"
        dt = time.perf_counter() - t0
        total_time += dt
        passed += int(ok)
        print(f"[{'PASS' if ok else 'FAIL'}] {case['id']} {case['question']} ({dt:.1f}s, {len(steps)} 步){detail}")

    print(f"\n得分 {passed}/{len(cases)}，总耗时 {total_time:.1f}s")
    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
