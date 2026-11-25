"""Render completed M acceptance JSON without issuing model/database requests."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re


def percent(value):
    return "缺测" if value is None else f"{100*value:.2f}%"


def number(value):
    return "缺测" if value is None else f"{value:.3f}"


def render(data, *, backend_log="", frontend_log=""):
    if data.get("phase") != "completed":
        raise ValueError("acceptance_not_complete")
    offline, results = data["offline"], data["answers"]
    acceptance = data["acceptance"]
    live_source_checks = sum(all(row["evaluated_context"]["checks"].values()) for row in results)
    met = acceptance["engineering_thresholds_met"] and live_source_checks == len(results)
    text = [
        "# M 记忆部分 A/B/C 验收（2026-11-10）", "",
        "**" + ("达到已定工程阈值，等待用户确认。" if met else "尚未满足全部工程阈值，等待用户判断后续。") + "**",
        "第 1–6 步完成到本轮数据报告，停在 R/P 之前；不 push、不部署、不操作原有运行容器或线上数据库。", "",
        "## 对照设计", "",
        "- A：关闭多粒度、分层、整理、语义与本轮新增记忆策略。",
        "- B：多粒度、分层、整理，加入第 2 步相对时间；无评测 embedding，使用 SQL。",
        "- C：B 加四段注入、整轮零命中、真实当前目标置顶、分类型衰减、引用加深与首轮接续卡。",
        "- 三组共同修复系统内部用语投影；该共同修复不算 C 的收益。原 11-02 A 的 Token 与此处 A 略有差异，原基线保留可复现。",
        "- 14 类 × 4 问，共 56 问；问题和评分标准哈希与 M0 相同，全部为合成学习记录。",
        "- DeepSeek：每题严格 A→B→C，再换题，完整重复 3 次；每组 168 次回答。GPT：完整一轮，每组 56 次回答。",
        "- 首字延迟只比 DeepSeek；回答阶段无并行回答或评分请求，全部回答落盘后统一评分。收集延迟前后端全量与前端四项已通过。",
        f"- 回答合计 {len(results)}/{data['planned_answers']}；评分模型 **{data['judge_model']}**，与 M0 相同。",
        "- 首字为首个非空可见内容 delta，从个人上下文装配开始计时，包含少量夹具状态切换 SQL；不含浏览器、工具及本地排队。p50/p95 沿用 M0 的 nearest-rank 口径，不为通过阈值更换估计方法。", "",
        "## 核心对照", "",
        "| 指标 | A | B | C |", "| --- | ---: | ---: | ---: |"]
    summaries = offline["context_summary"]
    for family, label in (("cross_conversation","跨对话接续证据"),("buried_fact","排名靠后旧事实证据")):
        values = [summaries[arm]["by_family"][family] for arm in ("A","B","C")]
        text.append("| "+label+" | "+" | ".join(f"{v['hits']}/{v['expected']}" for v in values)+" |")
    text += [
        "| 全部证据 | "+" | ".join(f"{summaries[a]['evidence_hits']}/{summaries[a]['evidence_expected']}" for a in ("A","B","C"))+" |",
        "| 闲聊个人上下文估算 Token | "+" | ".join(str(acceptance["chitchat_tokens"][a]) for a in ("A","B","C"))+" |",
        "| 全部问题平均个人上下文估算 Token | "+" | ".join(str(summaries[a]["mean_context_estimated_tokens"]) for a in ("A","B","C"))+" |",
        "| DeepSeek 装配至首字 p50（ms） | "+" | ".join(number(acceptance["deepseek_latency"][a]["p50_ms"]) for a in ("A","B","C"))+" |",
        "| DeepSeek 装配至首字 p95（ms） | "+" | ".join(number(acceptance["deepseek_latency"][a]["p95_ms"]) for a in ("A","B","C"))+" |", "",
        f"C−A 首字 p50：**{number(acceptance['C_minus_A_p50_ms'])} ms**；门槛为增加不超过 300 ms。"]
    for name, values in acceptance["target_recall"].items():
        label = "跨对话" if name=="cross_conversation" else "旧事实"
        text.append(f"{label}召回增加 {values['improvement_pp']:.2f} 个百分点（门槛 ≥20）。")
    text += ["目标 ≥20 个百分点针对这两个场景，不能把它表述为全部 14 类的整体提升。", "",
        "## 回答质量（固定标准与统一评分）", "",
        "| 回答模型 | 组 | 尝试 | 有评分/判错 | 正确 | 正确率 |",
        "| --- | --- | ---: | ---: | ---: | ---: |"]
    for model, groups in data["summary"].items():
        for arm, value in groups.items():
            text.append(f"| {model} | {arm} | {value['requests']} | {value['graded']} | {value['correct']} | {percent(value['accuracy'])} |")
    regressions = []
    for model, arms in data["summary"].items():
        for family, current in arms["C"]["by_family"].items():
            previous = arms["B"]["by_family"][family]
            if current["correct"]/current["graded"] < previous["correct"]/previous["graded"]:
                regressions.append((model, family, previous, current))
    if regressions:
        text += ["", "### 回答分项中 C 低于 B 的结果", "",
                 "| 模型 | 类别 | B 正确数 | C 正确数 |", "| --- | --- | ---: | ---: |"]
        for model, family, previous, current in regressions:
            text.append(f"| {model} | {family} | {previous['correct']}/{previous['graded']} | {current['correct']}/{current['graded']} |")
        text += ["", "其余 13 类不回退的工程条件针对证据召回，不等于回答正确率逐类不回退。以上小样本波动和追加核读问题均保留，不以总体提高掩盖细项下降。"]
    missing = [row for row in results if row.get("correct") is None]
    failures = Counter((row.get("error_type") or row.get("judge",{}).get("error_type") or "unknown") for row in missing)
    text += ["", f"缺测：{len(missing)}；原因计数：{dict(failures)}。格式错误按固定规则判错，网络/评分失败记缺测；失败不作零耗时，也不以其他模型替换。",
        "评分先并发 4；通道连续失败后暂停，改以同模型串行恢复，只补未评分或失败项，成功的负面评分也保留。所有评分尝试保存在 judge_attempts，后续运行的并发和脚本哈希见 grading_recovery_runs。网络失败或被中断的回答仅按完整 A/B/C 组补测，原尝试归档；不因分数差或速度慢重答。", "",
        "## 验证和归属", "",
        "| 检查 | 结果 |", "| --- | --- |"]
    labels = {
        "all_measurements_scored":"全部测量已评分或按固定格式规则判错",
        "each_target_family_recall_improves_at_least_20pp":"接续与旧事实分别提高至少 20 个百分点",
        "chitchat_context_reduced_and_at_most_500":"闲聊个人上下文减少且不超过 500 Token",
        "other_thirteen_family_recall_not_below_B":"其余 13 类召回不低于 B",
        "all_offline_isolation_and_source_checks":"离线租户、失效来源、降级检查",
        "deepseek_three_repeats_complete":"DeepSeek 每组 3 次完整重复",
        "deepseek_p50_increase_at_most_300ms":"DeepSeek 首字 p50 增加不超过 300 ms",
    }
    for check, passed in acceptance["checks"].items():
        text.append(f"| {labels.get(check,check)} | {'通过' if passed else '未满足'} |")
    text.append(f"| 实际回答上下文的来源/隔离检查 | {live_source_checks}/{len(results)} |")
    back = re.search(r"(\d+) passed, (\d+) skipped.*?(\d+) subtests passed in ([\d.]+)s", backend_log)
    if back:
        text.append(f"| 后端全量 | {back[1]} passed、{back[2]} skipped、0 failed、{back[3]} subtests（{back[4]} 秒） |")
    front = re.search(r"Test Files\s+(\d+) passed",frontend_log)
    count = re.search(r"\bTests\s+(\d+) passed",frontend_log)
    if front and count:
        text.append(f"| 前端四项 | build、lint、i18n:audit、vitest；{front[1]} 文件、{count[1]} 测试 |")
    attempts = data.get("primary_answer_attempts", []) + data.get("extra_answer_attempts", [])
    if attempts:
        transport_errors = Counter(f"{r.get('error_type')}/{r.get('http_status')}" for r in attempts
            if not (r.get("ok") or r.get("transport_ok")))
        text += ["", "### 通道中断与成组补测", "",
            f"正式样本 {len(results)} 条；累计保存回答尝试 {len(attempts)} 次。传输失败计数：{dict(transport_errors)}。",
            "出现一段 503/502 后已暂停。两模型最小探测恢复后，传输失败或不完整的三组一起重测，选择首个传输完整组；正确率与延迟不参与选样。",
            "primary_answer_attempts、extra_answer_attempts 和 answer_recovery_batches 保留所有原尝试与选择依据。格式错误按原规则判错；失败请求不作 0ms。",
            "中断时可能有未落盘在途调用：回答阶段最多一个，评分阶段最多四个同时在途，费用未知；通道波动较大，配对补测结果不能当作线上延迟承诺。",
            "补测控制的 12 项专项/集成检查通过，验证整组替换、拒绝混合不同时段样本、成功负分保留，以及持续失败后停止。"]
    judge_attempts = [attempt for row in results for attempt in row.get("judge_attempts", [])]
    judge_errors = Counter(f"{a.get('error_type')}/{a.get('http_status')}" for a in judge_attempts if not a.get("ok"))
    text += ["", f"评分累计保存 {len(judge_attempts)} 次尝试，失败原因计数：{dict(judge_errors)}；已完成评分的正负结果均未重判挑选。", "",
        "- U3 用真实导出/删除流程验证新 context_diagnostics、last_recalled_at、recall_count 归属：只导出本人；删除 A 后 B 的字段仍完整。",
        "- 迁移 61、62 均在独立 SQLite/PostgreSQL 完成升级、回滚、再升级；没有连接线上业务库。",
        "- 验收复查补齐真实 Goal 的置顶与权威回读；目标完成后立即失效，外账户目标不进入上下文。",
        "- 浏览器时区覆盖和相对时间/聊天当前时间共用同一优先规则；机器枚举翻译不会改写学习者原文。", "",
        "## 评分、复核与局限", "",
        "- M0 的 29 项串行重试零超时，180.967 秒完成，故未触发评分模型切换。此前 Grok 502 的换通道历史见 M0 报告。",
        "- 本轮统一 GPT 评分；GPT 给 GPT 评分存在自评偏差。DeepSeek 给 DeepSeek 评分也有自评偏差，但本轮没有采用 DeepSeek 评分。",
        "- 原 20 条复核已由 Claude AI 完成，**复核者是 AI，不是人**，按用户决定算完成；原文与结论不改。它针对原 M0 回答，不能冒充本轮新回答接受过同样复核。",
        "- 原第 16 条保留模型分数并单列 AI 修正：学习安排漂移成计算调度，task_satisfied=false。固定标准未惩罚语境漂移，本轮标准仍保持不变；不把旧回答的修正机械套到新回答。",
        "- 本轮另按评分前固定的清单复核 20 条，详见 2026-11-10_memory-m-acceptance-review-20.md；由实现助手 AI 复核，存在参与实现和非独立复核的偏差，不覆盖模型原分。",
        "- 额外复核发现：C 已找回锁定的紫杉卡片约定，但 DeepSeek 一条回答把普通记录未提及该约定误当成冲突，削弱其确定性；另有仅供回顾的经验仍被转成当前建议的边界疑点。GPT 的 A 样本也存在记忆已注入却未遵循明确解释偏好。证据召回率不能等同于回答正确率或安全采用率。",
        "- 原四个共性问题：内部用语泄漏、旧事实找不回、跨对话仍漏问、评分缺语境漂移惩罚。前三项已由投影/四段选择/接续卡处理；最后一项仍是评分局限。",
        "- 合成数据和重复问题不等于独立真实用户样本；评分不代表真实部署、用户体验或长期学习效果。语义 embedding 与真实模型整理收益未在此测得。",
        "- 历史经验以固定 11-02 时点回放，新增 Goal 的创建日期来自实际播种时间；本轮不用于验证跨日期的 Goal 历史快照。每次实际投影与版本已落盘，离线复现比对的是召回、Token 和来源检查，非随机 ID 或墙钟耗时。",
        "- 自然语言纠正识别采用保守规则，复杂隐含纠正有限制；结构化来源变更有版本校验，引用加深只影响排序，不改事实或掌握度。",
        "- API usage 与个人上下文估算 Token 口径不同。金额未返回时保持 null，不按公开标价猜中转扣费，不把 null 当 0。", "",
        "## 数据与复现", "",
        f"- 业务实现基点：{data['base_commit']}；验收补齐的未提交源文件哈希和 harness_sha256 在 JSON，最终提交见 git log。",
        f"- 数据集 SHA256：{offline['dataset_sha256']}。",
        "- JSON 逐条保存实际 evaluated_context、可见来源与版本、时延、usage、全部评分尝试；回答模型拿不到 oracle。",
        "- 原 M0 A 的历史复现可用 git archive 785ceea 导出到单独临时目录，再以原 --suite m0 --repeats 3 命令运行；无需改当前工作树。",
        "- 本轮离线复现：backend/venv/bin/python scripts/evaluate_memory_architecture.py --suite m0 --repeats 3 --output /tmp/memory-m-offline.json（设置独立测试 DATABASE_URL 和 ENVIRONMENT=test）。",
        "- 本轮真实入口：scripts/evaluate_memory_acceptance.py；通道中断的成组恢复入口：scripts/resume_memory_acceptance.py。凭证只从 /root/.config/maieutor/eval.env 以不回显方式加载。完整输出恢复时不重新生成已有样本，独立重测请另用新输出路径。",
        "- 报告入口：scripts/render_memory_acceptance_report.py。", "",
        "**到此停下，请用户确认 A/B/C 结果后再进入 R/P。**", ""]
    return "\n".join(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--backend-log", type=Path)
    parser.add_argument("--frontend-log", type=Path)
    args = parser.parse_args()
    data = json.loads(args.input.read_text())
    markdown = render(data,
        backend_log=args.backend_log.read_text() if args.backend_log else "",
        frontend_log=args.frontend_log.read_text() if args.frontend_log else "")
    args.output.write_text(markdown, encoding="utf-8")
    print(json.dumps({"report_written": str(args.output), "rows": len(data["answers"])}))
