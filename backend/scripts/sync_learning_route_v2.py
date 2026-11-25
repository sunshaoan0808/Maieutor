"""Import the user's reviewed 30-node AI application engineer V2 curriculum.

Default mode is dry-run; --apply requires the exact owner/goal and expected
active roadmap version. This script never rewrites existing tasks or evidence.
It reuses the Stage C draft -> review -> confirm service, not raw SQL changes.

Run (from repo root):
  cd backend && venv/bin/python scripts/sync_learning_route_v2.py
  cd backend && venv/bin/python scripts/sync_learning_route_v2.py --apply ...
For production use, prefer piping the prepared structured JSON to a one-off
python execution in the running backend with its configured DB connection.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

SOURCE_REL = "docs/learning/2026-11-15_ai-application-engineering-learning-roadmap-v2.md"
JSON_REL = "docs/learning/2026-11-15_ai-application-engineering-route-v2-structured.json"
COUNTS = {"S1": 6, "S2": 6, "S3": 6, "S4": 4, "S5": 5, "S6": 3}
STAGE_LABELS = {
    "S1": ("后端工程基础", "P0 必修：隔离环境的设备参数校验与可靠任务创建"),
    "S2": ("RAG 全链路", "P0 必修：从资料到证据到离线评测"),
    "S3": ("Agent 与 Runtime", "P0 必修：可授权、可恢复、可测试的工具调用"),
    "S4": ("文档处理与可靠性", "P0 必修：文档结构、证据定位、多存储恢复"),
    "S5": ("进阶工程能力", "P1 选修深化：不阻塞 S6 毕业验收"),
    "S6": ("项目答辩与综合验收", "P0 必修：从 S1 起并行积累，S4 后统一验收"),
}
STAGE_GATE_MARKERS = {
    "S1": "**S1 阶段通关门槛**",
    "S2": "**S2 阶段通关门槛**",
    "S3": "**S3 阶段通关门槛**",
    "S4": "**S4 阶段通关门槛**",
    "S5": "**S5 阶段通关门槛**",
    "S6": "**最终 P0 毕业标准**",
}
# Only document-grounded stage prerequisites, never inferred mastery.
UPSTREAM = {
    "R01": ["A06"],
    "G01": ["R06"],
    "D01": ["G06"],
    "E01": ["D04"],
    "I01": ["D04"],
}
FIRST_LESSONS = ["A02", "A03", "A05"]


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def read_curriculum(source: str) -> dict:
    headers = list(re.finditer(r"^## [2-7]\. (S[1-6])\s*[｜|].*$", source, re.M))
    assert [m.group(1) for m in headers] == list(COUNTS), "V2 stage headings changed"
    end_marker = source.index("\n## 8.", headers[-1].end())
    starts = [m.start() for m in headers] + [end_marker]
    stages = []
    all_codes = []
    node_meta = {}
    for i, match in enumerate(headers):
        stage_code = match.group(1)
        section = source[starts[i]:starts[i+1]]
        rows = []
        for line in section.splitlines():
            hit = re.match(r"^\|\s*\*\*([ARGDEI]\d{2})\s+(.+?)\*\*\s*\|\s*(.*?)\s*\|\s*(.*?)\s*\|\s*$", line)
            if not hit:
                continue
            code, name, scope, assessment = hit.groups()
            scope, assessment = normalize(scope), normalize(assessment)
            required = stage_code != "S5"
            level = re.search(r"L[0-4](?:→L[0-4])?", assessment)
            target_level = level.group(0) if level else "专项验收"
            rows.append({
                "title": f"{code} · {normalize(name)}",
                "why": f"学习范围：{scope}。目标等级：{target_level}。"
                       + ("P0 必修，按独立证据通关。" if required else "P1 可选深化，不阻塞 S6。"),
                "assessment_criteria": assessment,
                "required": required,
            })
            node_meta[code] = {"target_level": target_level, "required": required}
            all_codes.append(code)
        assert len(rows) == COUNTS[stage_code], (stage_code, len(rows))
        gate_token = STAGE_GATE_MARKERS[stage_code]
        assert gate_token in section, (stage_code, "missing acceptance gate")
        gate = section.split(gate_token, 1)[1]
        if stage_code == "S6":
            gate = gate.split("\n## ", 1)[0]
        gate_lines = []
        for line in gate.splitlines():
            line = line.strip()
            if line.startswith(("- ", "1. ", "2. ", "3. ", "4. ")) or line.startswith("其中"):
                gate_lines.append(re.sub(r"^(?:[-*]|\d+\.)\s*", "", line))
        gate_summary = "；".join(gate_lines)[:980]
        if not gate_summary:
            gate_summary = normalize(gate.split("\n\n", 1)[0])[:980]
        assert gate_summary, (stage_code, "no acceptance criteria")
        label, objective = STAGE_LABELS[stage_code]
        stages.append({
            "title": f"{stage_code} · {label}",
            "objective": objective,
            "exit_criteria": gate_summary,
            "nodes": rows,
        })
    assert len(all_codes) == 30 and len(all_codes) == len(set(all_codes))
    assert all(code in all_codes and all(dep in all_codes for dep in deps)
               for code, deps in UPSTREAM.items())
    assert all(node_meta[c]["required"] for c in FIRST_LESSONS)
    return {"stages": stages}


def preview_report(data: dict) -> dict:
    stages = data["stages"]
    return {
        "stage_counts": [len(s["nodes"]) for s in stages],
        "node_total": sum(len(s["nodes"]) for s in stages),
        "mandatory_nodes": sum(n["required"] for s in stages for n in s["nodes"]),
        "optional_nodes": sum(not n["required"] for s in stages for n in s["nodes"]),
        "first_three_lessons": FIRST_LESSONS,
        "upstream": UPSTREAM,
        "codes": [n["title"].split(" · ")[0] for s in stages for n in s["nodes"]],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Validate deterministic V2 curriculum JSON; never writes production")
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[2] / SOURCE_REL)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parents[2] / JSON_REL)
    parser.add_argument("--write-json", action="store_true")
    args = parser.parse_args()
    material = read_curriculum(args.source.read_text(encoding="utf-8"))
    report = preview_report(material)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.write_json:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(material, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("structured_json=", args.output)
