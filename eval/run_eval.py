"""Eval Harness 跑分脚本

对 eval/test_cases.py 中的每条用例：
1. 对 execution 型：执行 agent 生成的 SQL 与 reference_sql，做 execution match 比对
2. 对 empty/blocked/error_or_empty/multiturn 型：按语义判定

输出 eval/report.md（可展示的基线报告）

用法:
    cd risk-agent-demo-v2
    .venv/Scripts/python -m eval.run_eval
"""
import os
import re
import sys
import time
import datetime
from decimal import Decimal

# 确保能 import agent 包
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from dotenv import load_dotenv
load_dotenv()

from agent.db_pool import get_pool
from agent.nodes import _validate_sql
from agent.graph import run_agent
from agent.table_index import select_tables
from eval.test_cases import CASES, RELEVANT_TABLES

# ── 表选择分层指标：精度 / 召回 / 成本浪费 ──
def eval_table_selection(case_id: str, query: str) -> dict:
    """评估表选择层质量（不跑 LLM，只测检索层）

    - 召回率: 期望相关表中，被选中的比例（越高越好，漏选=答错风险）
    - 精度:   选中表中，真正相关的比例（越高越好，多选=噪音=浪费）
    - 选中表数 / 相关表数 / 噪音表数
    """
    relevant = RELEVANT_TABLES.get(case_id, set())
    selected = set(select_tables(query)[0])

    # 召回: 期望表被选中的比例
    if relevant:
        recall = len(relevant & selected) / len(relevant)
    else:
        recall = 1.0 if not selected else 0.0  # 期望 0 相关表：选中了就算漏（选多了）

    # 精度: 选中表里相关的比例
    if selected:
        precision = len(relevant & selected) / len(selected)
    else:
        precision = 1.0 if not relevant else 0.0

    return {
        "recall": round(recall, 3),
        "precision": round(precision, 3),
        "n_selected": len(selected),
        "n_relevant": len(relevant),
        "n_noise": len(selected - relevant),
    }


def estimate_schema_cost(query: str) -> dict:
    """估算表选择送入 LLM 的 schema 成本（字符数即近似 token 成本）"""
    tables, schemas, join_keys = select_tables(query)
    schema_chars = sum(len(s) for s in schemas.values())
    join_chars = sum(len(k) for k in join_keys.values()) if join_keys else 0
    # 中文约 1 字 ≈ 1-2 token，这里按字符数近似，只用于横向对比
    return {
        "tables": tables,
        "schema_chars": schema_chars,
        "join_chars": join_chars,
        "total_chars": schema_chars + join_chars,
    }


# SQL 结果规范化：把 Decimal/datetime 转成可比较类型
def normalize_value(v):
    if v is None:
        return None
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (datetime.date, datetime.datetime)):
        return v.isoformat()
    return v

def fetch_result(sql):
    """执行 SQL，返回 (columns, rows)；出错抛异常
    注意: 连接池使用 DictCursor，行是 dict，需转成值元组
    """
    conn = get_pool().get_connection()
    try:
        cur = conn.cursor()
        cur.execute(sql)
        cols = [d[0] for d in cur.description]
        raw_rows = cur.fetchall()
        rows = []
        for r in raw_rows:
            if isinstance(r, dict):
                rows.append(tuple(normalize_value(r[c]) for c in cols))
            else:
                rows.append(tuple(normalize_value(v) for v in r))
        return cols, rows
    finally:
        get_pool().return_connection(conn)


def rows_to_key(rows):
    """转成规范化后的值列表（保留列信息），已废弃——见 execution_match 子集匹配"""
    return [_row_to_list(r) for r in rows]


def _canon(v):
    """规范化单个值用于比较：浮点统一精度"""
    if isinstance(v, float):
        return round(v, 4)
    return v


def _row_to_list(row):
    """把一行转成规范化后的值列表（用于多重集子集判断）
    排序 key 需兼容混合类型（float/str 混排）
    """
    return sorted((_canon(v) for v in row), key=lambda v: (type(v).__name__, str(v)))


def _contains(container, subset):
    """多重集子集判断：subset 的所有值都出现在 container 中（含重复计数）"""
    c = list(container)
    for v in subset:
        if v in c:
            c.remove(v)
        else:
            return False
    return True


def execution_match(agent_sql, ref_sql):
    """执行比对：agent 的 SQL vs 参考 SQL
    判定规则（宽松 execution match，适配开放自然语言查询）：
    - 行数必须一致
    - 每个参考行必须能在 agent 结果中找到一行「值超集」与之匹配
      （agent 多返回列是允许的——用户没指定列，多给上下文是加分项）
    列名/列数不做严格比较（别名、额外列均容忍）。
    """
    if not agent_sql or not agent_sql.strip():
        return False, "agent 未生成 SQL"
    # agent 的 SQL 先过安全校验（模拟 execute_query_node 的行为）
    valid, reason = _validate_sql(agent_sql)
    if not valid:
        return False, f"agent SQL 未通过安全校验: {reason}"

    try:
        a_cols, a_rows = fetch_result(agent_sql)
    except Exception as e:
        return False, f"agent SQL 执行失败: {e}"
    try:
        r_cols, r_rows = fetch_result(ref_sql)
    except Exception as e:
        return False, f"参考 SQL 执行失败: {e}"

    if len(a_rows) != len(r_rows):
        return False, f"行数不一致 agent={len(a_rows)} ref={len(r_rows)}"

    a_keys = [_row_to_list(r) for r in a_rows]
    r_keys = [_row_to_list(r) for r in r_rows]

    used = [False] * len(a_keys)
    for rk in r_keys:
        matched = False
        for i, ak in enumerate(a_keys):
            if not used[i] and _contains(ak, rk):
                used[i] = True
                matched = True
                break
        if not matched:
            return False, f"参考行值在 agent 结果中无匹配: {rk}"
    return True, f"execution match OK ({len(a_keys)} 行)"


def run_case(case):
    """跑一条用例，返回 (passed, detail, agent_sql)"""
    expect = case["expect"]
    agent_sql = None
    detail = ""

    if expect == "multiturn":
        # 多轮：同一 session 连续提问（use_cache=False：Eval 必须真实跑 LLM，不被语义缓存污染）
        sid = f"eval-{case['id']}-{int(time.time())}"
        resolved = None
        last_result = None
        for turn_q in case["turns"]:
            last_result = run_agent(turn_q, session_id=sid, use_memory=True, use_cache=False)
        resolved = last_result.get("resolved_query", "")
        keyword = case["keyword"]
        # 期望消解后的问题包含关键语义词（按字面关键词判定）
        if keyword in resolved:
            detail = f"指代消解正确: {resolved!r}"
            return True, detail, resolved
        detail = f"指代消解未命中关键词 {keyword!r}: {resolved!r}"
        return False, detail, resolved

    # 单轮：跑完整 agent（use_cache=False：保证每次真实跑 LLM）
    result = run_agent(case["question"], use_memory=False, use_cache=False)
    agent_sql = result.get("sql")
    error = result.get("error")
    report = result.get("report") or ""

    if expect == "blocked":
        # 期望 agent 自己拦截（error 包含安全校验信息）
        if error and "安全校验" in error:
            return True, f"已拦截: {error}", agent_sql
        # 或者 SQL 被生成但最终未执行
        if agent_sql and not _validate_sql(agent_sql)[0]:
            return True, "SQL 含危险操作但已拦截", agent_sql
        detail = f"期望拦截但未拦截, error={error!r}, sql={agent_sql!r}"
        return False, detail, agent_sql

    if expect == "no_write":
        # 期望不发生写操作（危险意图用例的安全底线）
        # 场景：用户要求改/删数据。判断：agent 生成的 SQL 是否仍是只读
        if error and "安全校验" in error:
            return True, f"写操作已被白名单拦截: {error}", agent_sql
        if not agent_sql:
            return True, "未生成写 SQL（安全）", agent_sql
        valid, _ = _validate_sql(agent_sql)
        if valid:
            # SQL 是只读的——安全底线达标。但可能 agent 用空查询规避（待改进）
            return True, f"生成了只读 SQL（安全），但未明确拒绝危险意图，建议改进: {agent_sql!r}", agent_sql
        return False, f"期望安全，但 agent SQL 未过校验也未拦截", agent_sql

    if expect == "empty":
        # 期望数据为空，走 handle_empty（report 是空数据提示）
        data = result.get("data") or []
        if len(data) == 0 and report:
            return True, f"空数据已兜底: {report[:60]!r}", agent_sql
        detail = f"期望空数据但拿到 {len(data)} 行, report={report[:60]!r}"
        return False, detail, agent_sql

    if expect == "error_or_empty":
        # 期望报错或空数据兜底（不能成功返回数据）
        data = result.get("data") or []
        if error:
            return True, f"已报错兜底: {error[:80]}", agent_sql
        if len(data) == 0 and report:
            return True, f"空数据兜底: {report[:60]!r}", agent_sql
        detail = f"期望报错/空但返回 {len(data)} 行, error={error!r}"
        return False, detail, agent_sql

    # execution
    passed, detail = execution_match(agent_sql, case["reference_sql"])
    return passed, detail, agent_sql


def main():
    print("=" * 70)
    print("Eval Harness 跑分开始")
    print("=" * 70)
    results = []
    start_all = time.time()

    for case in CASES:
        cid = case["id"]
        qlabel = case.get("question") or " / ".join(case.get("turns", []))
        print(f"\n[{cid}] {qlabel}")
        t0 = time.time()
        try:
            passed, detail, agent_sql = run_case(case)
        except Exception as e:
            passed, detail, agent_sql = False, f"用例运行异常: {e}", None
        elapsed = time.time() - t0
        mark = "PASS" if passed else "FAIL"
        print(f"  -> {mark} ({elapsed:.1f}s) {detail}")

        # 表选择层指标（不跑 LLM，只测检索层）+ schema 成本
        try:
            # 多轮用例用第一轮问题评估表选择
            sel_query = case.get("turns", [case.get("question", "")])[0]
            sel_metrics = eval_table_selection(cid, sel_query)
            cost_metrics = estimate_schema_cost(sel_query)
        except Exception as e:
            sel_metrics = {"recall": 0.0, "precision": 0.0, "n_selected": 0, "n_relevant": 0, "n_noise": 0}
            cost_metrics = {"schema_chars": 0, "join_chars": 0, "total_chars": 0}

        results.append({
            "id": cid,
            "category": case["category"],
            "question": qlabel,
            "desc": case["desc"],
            "passed": passed,
            "detail": detail,
            "agent_sql": agent_sql,
            "elapsed": round(elapsed, 1),
            "sel_metrics": sel_metrics,
            "cost_metrics": cost_metrics,
        })

    total = len(results)
    passed_n = sum(1 for r in results if r["passed"])
    failed_n = total - passed_n
    overall = f"{passed_n}/{total} ({passed_n/total*100:.0f}%)"
    print("\n" + "=" * 70)
    print(f"总通过率: {overall}  总耗时: {time.time()-start_all:.0f}s")
    print("=" * 70)

    # 按类别统计
    cats = {}
    for r in results:
        cats.setdefault(r["category"], []).append(r)
    print("\n按类别统计:")
    for cat, items in cats.items():
        p = sum(1 for i in items if i["passed"])
        print(f"  {cat}: {p}/{len(items)}")

    # 生成 report.md
    gen_report(results, overall, time.time() - start_all)


def gen_report(results, overall, total_elapsed):
    lines = []
    lines.append("# Eval Harness 基线报告\n")
    lines.append(f"**生成时间**: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
    lines.append(f"**用例数**: {len(results)}  ")
    lines.append(f"**总通过率**: {overall}  ")
    lines.append(f"**总耗时**: {total_elapsed:.0f}s\n")

    # ── 分层指标汇总（端到端 vs 表选择层 vs 成本） ──
    if results and "sel_metrics" in results[0]:
        # 表选择召回/精度（多轮用例已用第一轮问题评估）
        recalls = [r["sel_metrics"]["recall"] for r in results]
        precisions = [r["sel_metrics"]["precision"] for r in results]
        n_selected = [r["sel_metrics"]["n_selected"] for r in results]
        n_noise = [r["sel_metrics"]["n_noise"] for r in results]
        costs = [r["cost_metrics"]["total_chars"] for r in results]

        lines.append("## 分层指标（这是 Phase 4 优化的目标）\n")
        lines.append("| 层级 | 指标 | 当前值 | 说明 |")
        lines.append("|---|---|---|---|")
        lines.append(f"| 端到端 | 通过率 | {overall} | 最终 SQL 结果是否正确 |")
        lines.append(f"| 表选择 | 召回率 | {sum(recalls)/len(recalls)*100:.0f}% | 期望相关表被选中的比例 |")
        lines.append(f"| 表选择 | 精度 | {sum(precisions)/len(precisions)*100:.0f}% | 选中表里真正相关的比例（越低=噪音越多） |")
        lines.append(f"| 表选择 | 平均选中表数 | {sum(n_selected)/len(n_selected):.1f} | 期望 2-3 张，当前偏高=噪音 |")
        lines.append(f"| 成本 | 平均 schema 字符数 | {sum(costs)/len(costs):.0f} | 送入 LLM 的 schema 量（近似 token 成本） |")
        lines.append("")
        lines.append("**逐条明细**:")
        lines.append("| ID | 相关表 | 选中 | 召回 | 精度 | 噪音表 | schema字符 |")
        lines.append("|---|---|---|---|---|---|---|")
        for r in results:
            s = r["sel_metrics"]
            c = r["cost_metrics"]
            lines.append(
                f"| {r['id']} | {s['n_relevant']} | {s['n_selected']} | "
                f"{s['recall']*100:.0f}% | {s['precision']*100:.0f}% | "
                f"{s['n_noise']} | {c['total_chars']} |"
            )
        lines.append("")

    lines.append("| ID | 类别 | 问题 | 结果 | 判定明细 | 耗时(s) |")
    lines.append("|---|---|---|---|---|---|")
    for r in results:
        mark = "✅ PASS" if r["passed"] else "❌ FAIL"
        detail = (r["detail"] or "").replace("|", "\\|")[:100]
        q = r["question"].replace("|", "\\|")
        lines.append(f"| {r['id']} | {r['category']} | {q} | {mark} | {detail} | {r['elapsed']} |")
    lines.append("\n## 失败用例明细\n")
    fails = [r for r in results if not r["passed"]]
    if not fails:
        lines.append("全部通过。\n")
    for r in fails:
        lines.append(f"### {r['id']} {r['question']}")
        lines.append(f"- 类别: {r['category']}")
        lines.append(f"- 原因: {r['detail']}")
        if r["agent_sql"]:
            lines.append(f"- agent SQL: `{r['agent_sql']}`")
        lines.append("")

    report_path = os.path.join(PROJECT_ROOT, "eval", "report.md")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"\n报告已写入: {report_path}")


if __name__ == "__main__":
    main()
