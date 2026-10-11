"""Idempotently install the user-approved JH-driven learning roadmap into Mnemox native models.

Run inside deployed backend container. Never manufactures mastery/evidence.
"""
import asyncio
import os
from datetime import date, timedelta
from sqlalchemy import select
from app.database import async_session_maker
from app.models.user import User
from app.models.goal import Goal, Task
from app.models.concept import Concept, ConceptEdge
from app.models.daily_plan import DailyPlan
from app.services.concept_service import upsert_concept

USER_EMAIL = os.environ.get("MNEMOX_IMPORT_USER_EMAIL")
GOAL_NAME = "AI 应用开发求职学习路线 V1（JH 驱动）"
START = date(2026, 10, 10)

# (phase, phase objective, items[(topic, aim, relative day or None, kind)])
PHASES = [
 ("P0-A｜工具调用与 LangChain 基础", "先打通调用原理，再学 ChatModel、Messages、Tool、Runnable，最后进入 Agent Loop。", [
  ("Tool Calling 原理与调用链", "模型决定调用，应用执行；描述角色边界，手写单工具调用；检查 function arguments。",0,"learn"),
  ("JSON Schema、Pydantic 与参数安全", "为工具设计 schema、校验输入、处理缺参和类型错误。",1,"practice"),
  ("LangChain 核心：ChatModel、Messages、Tools", "用 LangChain 复现同一工具调用，理解 langchain-core 组件。",2,"learn"),
  ("LangChain：Runnable、结构化输出与 Prompt", "把模型、校验和工具连接起来；理解链式调用的边界。",3,"practice"),
  ("Agent Loop：Planner → Tool → Observation", "自己实现循环、工具选择、终止条件、最大步数及成本限制。",4,"practice"),
  ("多工具 Agent 与失败处理", "至少两个工具，处理工具超时、错误结果、重试及上下文更新。",5,"practice"),
  ("第一周验收：独立解释并重现", "无 AI 代写核心逻辑，演示多工具 Agent 并解释为何停止。",6,"summarize"),
 ]),
 ("P0-B｜LangGraph 与可靠 Agent", "掌握 StateGraph、条件路由、Checkpoint，和 Mnemox AgentKernel 作真实对照。", [
  ("LangGraph State、Node、Edge", "构建最小状态图，理解与普通 LangChain 调用的差异。",7,"learn"),
  ("条件路由与 ToolNode", "按模型输出选择工具或终止；对照原生循环的执行轨迹。",8,"practice"),
  ("Checkpoint 与 Interrupt / Human-in-the-loop", "中断任务、等待用户确认、恢复；明确副作用工具的执行边界。",9,"practice"),
  ("Agent 幂等、重试、限时与故障恢复", "用真实故障演练，区分重试安全与重复副作用。",11,"practice"),
  ("LangGraph vs Mnemox AgentKernel", "对照状态恢复、成本预算、SSE、Planner 回退；写出取舍理由。",13,"summarize"),
 ]),
 ("P0-C｜RAG 检索与可复现评测", "从检索链路走向可解释的效果提升，而不是仅仅记指标公式。", [
  ("RAG 召回系统复盘", "Chunk、Embedding、BM25、Dense、Hybrid、RRF、Rerank、证据定位。",14,"review"),
  ("构建 RAG 黄金测试集", "准备 30–50 条问题、答案、证据及难度标签，避免泄漏。",16,"practice"),
  ("检索指标 Recall@K、Precision@K、MRR、NDCG", "实现计算与排序对比，区分召回与排序质量。",18,"practice"),
  ("答案忠实度、拒答、延迟和成本", "校验引用证据、无答案场景和工程性能。",19,"practice"),
  ("A/B 检索实验与面试评测报告", "比较关键词、Dense、Hybrid+Rerank；说明提升口径与局限。",20,"summarize"),
 ]),
 ("P1-C｜Prompt、MCP 与框架实践", "基于 Agent 主线复用 LangChain，并把协议接入实际项目。", [
  ("Prompt 版本化、Few-shot、上下文管理", "构建固定测试输入，比较提示词输出的准确性和稳定性。",21,"learn"),
  ("LangChain 组件整合：Retriever/Runnable", "组合检索、工具和模型；明确框架能做什么、不能做什么。",23,"practice"),
  ("MCP Client、Server、Tools、Resources", "编写最小 MCP Server，校验权限和工具边界。",25,"practice"),
  ("上下文压缩、结构化输出与异常治理", "输出 schema 检查、token 预算、fallback 与对抗性测试。",27,"practice"),
 ]),
 ("P1-D｜Python 后端与工程化", "将项目已有能力从'做过'升级为能够独立解释、验证和排障。", [
  ("Python asyncio 与 FastAPI 深化", "协程/线程/进程区别、超时取消、错误传播和并发控制。",28,"learn"),
  ("PostgreSQL 事务、索引、Redis、Celery", "对照 AI 标书系统 Outbox、幂等、任务租约和数据一致性。",30,"practice"),
  ("Docker Compose、Linux 与日志 Trace", "在隔离环境部署、模拟故障，统计 P95 延迟与错误率。",32,"practice"),
  ("项目面试案例与工程验收", "整理三份可复核案例：可靠性、召回评测、性能诊断。",34,"summarize"),
 ]),
 ("P2｜后续知识储备（不排期）", "仅作为 backlog；P0/P1 阶段验收后再重新评估需求与优先级。", [
  ("PyTorch 与 Transformer 深入", "当前未排期；基础原理与训练机制。",None,"learn"),
  ("LoRA、SFT 与模型微调", "当前未排期；与 RAG / Prompt 的技术取舍。",None,"learn"),
  ("vLLM、推理部署与模型服务", "当前未排期；推理吞吐、并发和部署。",None,"learn"),
  ("Kubernetes 与复杂多 Agent", "当前未排期；确有岗位需求再深入。",None,"learn"),
  ("Java / Spring Boot 深入", "当前未排期；仅在目标 JD 强需求时提升优先级。",None,"learn"),
 ]),
]

KNOWLEDGE = [
 ("Tool Calling","模型生成工具调用意图，宿主应用负责执行并返回结果。"),
 ("JSON Schema / Pydantic","工具输入输出的结构约束与有效性验证。"),
 ("LangChain ChatModel / Messages","模型调用和消息抽象，属于 LangChain 最小基础。"),
 ("LangChain Tools / Runnable","工具适配、调用序列和可组合操作。"),
 ("Agent Loop","Planner、Tool、Observation 反复决策，直到终止。"),
 ("Agent State / Memory","执行中状态与持久化长期记忆的职责区分。"),
 ("LangGraph StateGraph","以 State、Node、Edge 和条件路由编排多步工作流。"),
 ("Checkpoint / Interrupt","持久化恢复和人机协作边界。"),
 ("Agent 可靠性与幂等","超时、重试、恢复、成本和写操作确认。"),
 ("RAG Hybrid Retrieval","关键词和稠密向量融合、证据召回和重排。"),
 ("RAG 检索评测","Recall@K、Precision@K、MRR、NDCG 及黄金集。"),
 ("RAG 答案忠实度","回答与证据一致性、拒答、延迟和成本。"),
 ("Prompt Engineering","结构化提示词、Few-shot、版本化与稳定性。"),
 ("MCP Client / Server","外部工具能力发现与接入、认证和权限。"),
 ("Python asyncio / FastAPI","异步并发、超时取消、请求处理和回归测试。"),
 ("PostgreSQL / Redis / Celery","事务、消息任务、幂等、租约与一致性。"),
 ("Docker / Linux / Observability","部署、运行、日志追踪、P95 和故障定位。"),
]
PREREQUISITES = [
 ("Tool Calling","JSON Schema / Pydantic"), ("Tool Calling","LangChain ChatModel / Messages"),
 ("LangChain ChatModel / Messages","LangChain Tools / Runnable"),
 ("LangChain Tools / Runnable","Agent Loop"), ("Agent Loop","Agent State / Memory"),
 ("Agent State / Memory","LangGraph StateGraph"), ("LangGraph StateGraph","Checkpoint / Interrupt"),
 ("Checkpoint / Interrupt","Agent 可靠性与幂等"),
 ("RAG Hybrid Retrieval","RAG 检索评测"), ("RAG 检索评测","RAG 答案忠实度"),
 ("Tool Calling","MCP Client / Server"),
]

async def main():
 if not USER_EMAIL: raise RuntimeError("Set MNEMOX_IMPORT_USER_EMAIL before running")
 async with async_session_maker() as db:
  users = (await db.execute(select(User).where(User.email == USER_EMAIL, User.is_active == True))).scalars().all()
  if len(users)!=1: raise RuntimeError("Target user mapping not unique; no writes")
  uid = int(users[0].id)
  goals=(await db.execute(select(Goal).where(Goal.user_id==uid, Goal.title==GOAL_NAME))).scalars().all()
  if len(goals)>1: raise RuntimeError("Duplicate goals; no writes")
  goal=goals[0] if goals else Goal(user_id=uid,title=GOAL_NAME,description="JH 真实 JD 信号 + 简历工程证据。P0 工具调用→LangChain 最小基础→Agent Loop→LangGraph→RAG 评测；P1 MCP、Prompt、后端可靠性；P2 暂缓不排期。每日实际掌握度仅由练习/答题证据决定。",target_level="能独立实现、测试、解释生产级 AI Agent 应用",status="active",deadline=START+timedelta(days=34),plan_total_days=35,plan_start_date=START,plan_study_days_per_week=5)
  if not goals: db.add(goal); await db.flush()
  phases_created=tasks_created=0
  for phase_name,objective,items in PHASES:
   rows=(await db.execute(select(Task).where(Task.goal_id==goal.id, Task.parent_task_id==None, Task.title==phase_name))).scalars().all()
   if len(rows)>1: raise RuntimeError("Duplicate phase titles")
   parent=rows[0] if rows else Task(goal_id=goal.id,title=phase_name,description=objective,task_type="learn",status="pending")
   if not rows: db.add(parent); await db.flush(); phases_created+=1
   for title,desc,day,kind in items:
    existing=(await db.execute(select(Task).where(Task.goal_id==goal.id,Task.parent_task_id==parent.id,Task.title==title))).scalar_one_or_none()
    if existing: continue
    db.add(Task(goal_id=goal.id,parent_task_id=parent.id,title=title,description=desc,task_type=kind,planned_date=START+timedelta(days=day) if day is not None else None,status="pending"))
    tasks_created+=1
  await db.flush()
  names={}
  for name,description in KNOWLEDGE:
   obj=await upsert_concept(db,uid,name,description=description,source="manual",review_status="confirmed")
   if obj is None: raise RuntimeError("Concept was not created: "+name)
   names[name]=obj.id
  edges_created=0
  for before,after in PREREQUISITES:
   first,second=names[before],names[after]
   existing=await db.scalar(select(ConceptEdge).where(ConceptEdge.user_id==uid,ConceptEdge.from_concept_id==first,ConceptEdge.to_concept_id==second,ConceptEdge.edge_type=="prerequisite_of"))
   if existing: continue
   db.add(ConceptEdge(user_id=uid,from_concept_id=first,to_concept_id=second,edge_type="prerequisite_of",confidence=1.0,source="manual",review_status="confirmed"))
   edges_created+=1
  plans_created=0
  for day,subject,task in [
   (0,"认识 Tool Calling 的执行边界","画出模型→工具→结果的调用链，独立实现单工具 Demo；准备 3 个失败输入"),
   (1,"Schema 与工具参数校验","使用 Pydantic 限制工具输入，处理缺参、错误类型与超时"),
   (2,"LangChain 最小核心","ChatModel、Messages、Tools，复现此前工具调用并解释抽象层")]:
   daystr=(START+timedelta(days=day)).isoformat()
   found=await db.scalar(select(DailyPlan).where(DailyPlan.user_id==uid,DailyPlan.date==daystr))
   if found: continue
   db.add(DailyPlan(user_id=uid,date=daystr,content=f"# AI Agent 学习路线 V1 · {daystr}\n\n**今天主题：{subject}**\n\n- [ ] {task}\n- [ ] 记录运行结果、真实错误及解决方式（不能只记录'看懂了'）\n- [ ] 不看笔记，用自己的话解释今天知识点，并给出一个反例\n\n## 费曼复盘\n今天最重要的概念是什么？为什么需要它？如果参数错误会发生什么？\n\n## 下一次复习\n根据实际练习、错题及 Mnemox 掌握度安排，不预设已学会。\n"))
   plans_created+=1
  await db.commit()
  print({"goal_id":goal.id,"new_phases":phases_created,"new_tasks":tasks_created,"concepts":len(names),"new_edges":edges_created,"new_daily_plans":plans_created,"p2_unscheduled":5,"user_id":uid})
asyncio.run(main())
