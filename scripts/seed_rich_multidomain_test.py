"""Seed rich multi-domain learning data (Finance, Neuroscience, Cognitive Science, AI Agent)
into the dedicated `test` account (user_id=3) for visual & product showcase.

Run inside backend container:
  docker exec -i mnemox-backend-1 python - < scripts/seed_rich_multidomain_test.py
"""
from __future__ import annotations

import asyncio
import json
import random
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

import app.models  # noqa: F401
from app.database import async_session_maker, close_db
from app.models.anki import AnkiCard
from app.models.concept import Concept, ConceptEdge, ConceptLink
from app.models.goal import Goal, Task
from app.models.learner_model import LearnerEvidence, UserConceptState
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, Material
from app.models.note import Note
from app.models.pomodoro import Pomodoro
from app.models.user import User
from app.services.learner_model_service import LEARNER_MODEL_VERSION
from app.services.roadmap_canvas_service import import_canvas
from app.services.roadmap_version_service import confirm_draft

SEED_TAG = "RICH_MULTIDOMAIN_V1"
TARGET_USERNAME = "test"
TARGET_USER_ID = 3
DIMENSIONS = ("design", "principle", "code_reading", "debugging", "independent_implementation")


def _norm(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


DOMAINS: list[dict[str, Any]] = [
    {
        "key": "agent",
        "direction_key": "ai_application",
        "goal_title": "AI Agent 生产架构实战",
        "goal_desc": "系统掌握大模型工具调用、记忆分层、混合检索与评测可观测，具备独立交付生产级 Agent 的能力。",
        "material_title": "生产级 AI Agent 架构与评测实战",
        "chapters": [
            ("大模型推理与结构化输出", [
                ("Transformer注意力机制", "自注意力计算与位置编码基础", "mastered", 0.92, 5, False),
                ("Token预算与上下文窗口", "长上下文衰减与窗口配额管理", "mastered", 0.89, 5, False),
                ("JSON Schema结构化输出", "强类型约束输出与校验兜底", "mastered", 0.91, 4, False),
                ("Prompt工程与思维链(CoT)", "少样本引导与分步推理拆解", "mastered", 0.88, 4, True),
                ("流式输出(SSE)与取消控制", "服务端事件流与中断清理机制", "mastered", 0.86, 4, False),
            ]),
            ("Tool Calling 与协议生态", [
                ("Tool Calling函数路由", "工具声明、参数解析与调度循环", "mastered", 0.87, 5, False),
                ("MCP模型上下文协议", "标准化工具与资源连接协议", "needs_validation", 0.74, 3, False),
                ("工具权限边界与沙箱隔离", "最小权限授权与执行隔离策略", "learning", 0.46, 2, True),
                ("幂等执行与失败重试", "跨进程幂等键与退避重试机制", "learning", 0.51, 2, False),
                ("Prompt注入防御护栏", "指令数据分离与不可信输入过滤", "pending", 0.0, 0, False),
            ]),
            ("多步规划与反思循环", [
                ("ReAct推理行动循环", "思考-行动-观察迭代控制流", "mastered", 0.85, 4, False),
                ("Plan-and-Execute分层规划", "全局任务拆解与动态重规划", "learning", 0.66, 3, False),
                ("Tree of Thoughts搜索", "多分支推理评估与剪枝策略", "learning", 0.44, 1, False),
                ("Self-Reflection自我反思", "基于执行反馈的错误自纠机制", "needs_validation", 0.72, 3, False),
                ("多智能体协作(Multi-Agent)", "角色分工、路由与共识仲裁", "not_started", 0.0, 0, False),
            ]),
            ("记忆分层与上下文工程", [
                ("工作记忆与摘要压缩", "滑动窗口与增量摘要保真压缩", "mastered", 0.84, 4, False),
                ("长期语义记忆(Episodic/Semantic)", "情景轨迹与结构化事实沉淀", "learning", 0.68, 3, False),
                ("Checkpoint断点恢复", "持久化状态快照与长任务续跑", "needs_validation", 0.76, 3, True),
                ("Handoff任务交接协议", "跨会话上下文交接与状态同步", "learning", 0.48, 2, False),
                ("上下文污染与漂移抑制", "冗余工具输出裁剪与注意力锚定", "pending", 0.0, 0, False),
            ]),
            ("RAG 混合检索与证据溯源", [
                ("文档语义切片(Chunking)", "结构感知切块与重叠边界设计", "mastered", 0.90, 5, False),
                ("Dense与Sparse混合检索", "向量语义与关键词稀疏互补", "mastered", 0.86, 4, False),
                ("BM25与向量召回融合", "倒数排名融合(RRF)加权策略", "learning", 0.69, 3, False),
                ("Cross-Encoder重排(Rerank)", "精细相关性打分与召回提纯", "learning", 0.42, 2, True),
                ("引用忠实度与幻觉检测", "逐句证据归因与无据拒答控制", "needs_validation", 0.75, 3, False),
            ]),
            ("Agent 评测与可观测护栏", [
                ("Agent轨迹评测(Trajectory Eval)", "工具选择与步骤效率全路径评估", "not_started", 0.0, 0, False),
                ("LLM-as-a-Judge基准设计", "评分量表校准与一致性检验", "learning", 0.49, 2, False),
                ("回归测试集与金标构建", "代表性难例沉淀与版本对比", "not_started", 0.0, 0, False),
                ("Token成本控制与模型路由", "难易分级路由与缓存降本", "learning", 0.64, 2, False),
                ("全链路Trace可观测性", "Span追踪、延迟剖析与灰度护栏", "pending", 0.0, 0, False),
            ]),
        ],
        "edges": [
            ("Transformer注意力机制", "Token预算与上下文窗口", "prerequisite_of"),
            ("Token预算与上下文窗口", "Prompt工程与思维链(CoT)", "prerequisite_of"),
            ("JSON Schema结构化输出", "Tool Calling函数路由", "prerequisite_of"),
            ("Tool Calling函数路由", "MCP模型上下文协议", "prerequisite_of"),
            ("Tool Calling函数路由", "工具权限边界与沙箱隔离", "prerequisite_of"),
            ("工具权限边界与沙箱隔离", "幂等执行与失败重试", "prerequisite_of"),
            ("Tool Calling函数路由", "ReAct推理行动循环", "prerequisite_of"),
            ("ReAct推理行动循环", "Plan-and-Execute分层规划", "prerequisite_of"),
            ("ReAct推理行动循环", "Self-Reflection自我反思", "prerequisite_of"),
            ("Plan-and-Execute分层规划", "Tree of Thoughts搜索", "related_to"),
            ("Plan-and-Execute分层规划", "多智能体协作(Multi-Agent)", "prerequisite_of"),
            ("工作记忆与摘要压缩", "长期语义记忆(Episodic/Semantic)", "prerequisite_of"),
            ("长期语义记忆(Episodic/Semantic)", "Checkpoint断点恢复", "prerequisite_of"),
            ("Checkpoint断点恢复", "Handoff任务交接协议", "prerequisite_of"),
            ("文档语义切片(Chunking)", "Dense与Sparse混合检索", "prerequisite_of"),
            ("Dense与Sparse混合检索", "BM25与向量召回融合", "prerequisite_of"),
            ("BM25与向量召回融合", "Cross-Encoder重排(Rerank)", "prerequisite_of"),
            ("Cross-Encoder重排(Rerank)", "引用忠实度与幻觉检测", "prerequisite_of"),
            ("引用忠实度与幻觉检测", "Agent轨迹评测(Trajectory Eval)", "prerequisite_of"),
            ("Agent轨迹评测(Trajectory Eval)", "LLM-as-a-Judge基准设计", "prerequisite_of"),
            ("LLM-as-a-Judge基准设计", "回归测试集与金标构建", "prerequisite_of"),
            ("流式输出(SSE)与取消控制", "全链路Trace可观测性", "related_to"),
            ("Token预算与上下文窗口", "Token成本控制与模型路由", "related_to"),
            ("工具权限边界与沙箱隔离", "Prompt注入防御护栏", "related_to"),
            ("工作记忆与摘要压缩", "上下文污染与漂移抑制", "related_to"),
        ],
        "roadmap_stages": [
            ("工程基座与工具协议", "夯实结构化输出、流式交互与安全工具调用循环", "独立实现带权限校验和流式取消的最小 Agent Runtime", [
                ("JSON Schema结构化输出", "模型输出必须经过强类型校验才可进入工具执行层", "独立写出 Pydantic 校验与错误回传循环"),
                ("流式输出(SSE)与取消控制", "实时反馈与客户端中断清理决定交互体验下限", "实现可取消的 SSE 流式端点并验证无资源泄漏"),
                ("Tool Calling函数路由", "掌握从模型选择工具到应用执行并回填结果的完整协议", "独立编写多工具注册表与路由分发器"),
                ("工具权限边界与沙箱隔离", "防止模型越权执行高危写操作或泄露敏感凭证", "实现读写权限分层与高危动作二次确认拦截"),
            ]),
            ("检索增强与记忆工程", "打通混合召回重排与跨会话持久化记忆", "在真实文档库上完成可溯源混合检索与断点恢复", [
                ("文档语义切片(Chunking)", "切片粒度直接决定向量召回精度与上下文完整度", "实现按标题层级切块并保持段落边界完整"),
                ("Dense与Sparse混合检索", "解决纯向量检索对型号、代码和专有名词失灵问题", "实现向量 + BM25 融合召回并对比召回率"),
                ("Cross-Encoder重排(Rerank)", "精排显著压缩无关上下文并提升回答忠实度", "接入重排并验证 Top-5 命中率提升"),
                ("Checkpoint断点恢复", "支持长程任务中途失败或等待确认后无损续跑", "持久化运行状态并在重启后安全恢复执行"),
            ]),
            ("规划反思与生产评测", "构建可量化回归评测与成本可观测护栏", "建立自动化轨迹评测集并上线 Token 预算监控", [
                ("ReAct推理行动循环", "构建可控步数上限与终止条件的推理执行循环", "独立实现带步数预算和死循环检测的 ReAct 执行器"),
                ("Self-Reflection自我反思", "利用执行报错与验证信号自主修正策略", "设计单轮反思纠偏并验证失败案例修复率"),
                ("Agent轨迹评测(Trajectory Eval)", "超越端到端打分，定位哪一步工具调用走偏", "构建 20 条评测轨迹并统计工具准确率与步数"),
                ("回归测试集与金标构建", "防止 Prompt 或模型升级引发隐性能力倒退", "沉淀金标数据集并跑通版本对比回归报告"),
            ]),
        ],
    },
    {
        "key": "finance",
        "direction_key": "general",
        "goal_title": "现代金融与资产配置体系",
        "goal_desc": "建立从现金流折现、投资组合理论到固定收益、衍生品风险对冲与行为金融的完整分析框架。",
        "material_title": "现代金融与资产配置实战手册",
        "chapters": [
            ("货币时间价值与折现估值", [
                ("复利与现值折现(DCF)", "自由现金流折现与终值敏感性", "mastered", 0.94, 5, False),
                ("通胀与实际利率", "费雪方程式与购买力侵蚀效应", "mastered", 0.89, 4, False),
                ("自由现金流(FCF)", "经营现金流与资本开支核算", "mastered", 0.87, 4, False),
                ("估值安全边际", "内在价值区间与下行风险缓冲", "mastered", 0.85, 4, True),
                ("ROE杜邦分析", "净利率、周转率与财务杠杆拆解", "mastered", 0.88, 4, False),
            ]),
            ("投资组合与资产定价", [
                ("现代投资组合理论(MPT)", "均值-方差有效前沿与分散化收益", "mastered", 0.86, 4, False),
                ("CAPM与Beta系数", "系统性风险溢价与无风险利率基准", "needs_validation", 0.74, 3, False),
                ("夏普比率与风险调整收益", "单位波动率超额收益衡量", "mastered", 0.91, 5, False),
                ("资产相关性矩阵", "股债商品低相关性配置原理", "learning", 0.67, 3, False),
                ("因子投资(价值/质量)", "多因子暴露与风格周期轮动", "pending", 0.0, 0, False),
            ]),
            ("护城河与基本面透视", [
                ("护城河与资本回报率(ROIC)", "超额资本回报与竞争壁垒持续性", "mastered", 0.84, 4, False),
                ("有效市场假说", "弱式/半强式/强式有效边界与异象", "learning", 0.71, 3, False),
                ("股债性价比(ERP)", "盈利收益率减十年期国债利差", "needs_validation", 0.76, 3, True),
                ("流动性溢价", "买卖价差与极端行情流动性枯竭", "learning", 0.45, 2, False),
                ("指数基金再平衡", "阈值再平衡与逆向纪律收益", "mastered", 0.88, 4, False),
            ]),
            ("固定收益与宏观周期", [
                ("久期与凸性", "债券价格对利率变动的二阶敏感度", "learning", 0.43, 2, True),
                ("收益率曲线倒挂", "长短端利差与经济衰退先行信号", "learning", 0.68, 3, False),
                ("信用利差", "违约风险溢价与高收益债周期", "learning", 0.62, 2, False),
                ("美联储资产负债表", "扩表缩表与全球美元流动性传导", "learning", 0.48, 2, False),
                ("宏观经济周期(美林时钟)", "增长与通胀四象限资产轮动", "needs_validation", 0.73, 3, False),
            ]),
            ("衍生品与风险管理", [
                ("Black-Scholes期权定价", "隐含波动率、时间价值与希腊字母", "learning", 0.39, 1, True),
                ("Delta中性对冲", "动态调整头寸剥离方向性敞口", "not_started", 0.0, 0, False),
                ("凯利公式仓位管理", "赔率与胜率下的长期复利最优仓位", "mastered", 0.85, 4, False),
                ("最大回撤控制", "非对称亏损恢复曲线与风控止损", "mastered", 0.87, 4, False),
                ("尾部风险与黑天鹅", "肥尾分布与极端相关性趋近于 1", "pending", 0.0, 0, False),
            ]),
            ("行为金融与量化纪律", [
                ("前景理论与损失厌恶", "亏损痛苦约为等额盈利喜悦的 2 倍", "mastered", 0.92, 5, False),
                ("均值回归与动量效应", "短期趋势延续与长期估值回归", "learning", 0.69, 3, False),
                ("汇率利率平价", "利差套息交易与汇率波动风险", "learning", 0.49, 2, False),
                ("量化回测过拟合防范", "样本外验证与幸存者偏差剔除", "not_started", 0.0, 0, False),
                ("隐含波动率微笑", "期权市场对左尾崩盘的定价偏斜", "pending", 0.0, 0, False),
            ]),
        ],
        "edges": [
            ("复利与现值折现(DCF)", "自由现金流(FCF)", "prerequisite_of"),
            ("自由现金流(FCF)", "估值安全边际", "prerequisite_of"),
            ("ROE杜邦分析", "护城河与资本回报率(ROIC)", "prerequisite_of"),
            ("通胀与实际利率", "收益率曲线倒挂", "prerequisite_of"),
            ("现代投资组合理论(MPT)", "CAPM与Beta系数", "prerequisite_of"),
            ("现代投资组合理论(MPT)", "夏普比率与风险调整收益", "prerequisite_of"),
            ("现代投资组合理论(MPT)", "资产相关性矩阵", "prerequisite_of"),
            ("资产相关性矩阵", "指数基金再平衡", "prerequisite_of"),
            ("夏普比率与风险调整收益", "凯利公式仓位管理", "related_to"),
            ("凯利公式仓位管理", "最大回撤控制", "prerequisite_of"),
            ("久期与凸性", "收益率曲线倒挂", "related_to"),
            ("收益率曲线倒挂", "宏观经济周期(美林时钟)", "prerequisite_of"),
            ("美联储资产负债表", "信用利差", "prerequisite_of"),
            ("Black-Scholes期权定价", "Delta中性对冲", "prerequisite_of"),
            ("Black-Scholes期权定价", "隐含波动率微笑", "prerequisite_of"),
            ("有效市场假说", "前景理论与损失厌恶", "contradicts"),
            ("股债性价比(ERP)", "宏观经济周期(美林时钟)", "related_to"),
            ("最大回撤控制", "尾部风险与黑天鹅", "related_to"),
            ("均值回归与动量效应", "量化回测过拟合防范", "prerequisite_of"),
        ],
        "roadmap_stages": [
            ("估值与财报基石", "看懂现金流折现、盈利质量与安全边际", "独立完成一家上市公司的 DCF 敏感性与杜邦拆解", [
                ("复利与现值折现(DCF)", "所有资产定价的底层第一性原理", "独立搭建 3 情景折现表并解释折现率敏感性"),
                ("自由现金流(FCF)", "区分账面利润与真正可分配现金", "从年报现金流量表还原真实自由现金流"),
                ("ROE杜邦分析", "拆解高回报来源是利润率、周转率还是高杠杆", "对比同行业两家公司杜邦三因子差异"),
            ]),
            ("组合构建与宏观周期", "掌握资产分散化、风险调整收益与利率周期", "设计一套跨资产组合并测算历史最大回撤与夏普比率", [
                ("现代投资组合理论(MPT)", "理解分散化如何降低组合波动而不牺牲预期收益", "推导两资产组合方差并绘制有效前沿"),
                ("夏普比率与风险调整收益", "剥离高杠杆假象，评估真实风险收益比", "计算组合夏普比率并识别低效风险敞口"),
                ("久期与凸性", "利率每变动 1% 对长债净值的精确冲击测算", "推导修正久期并分析利率上行风险"),
            ]),
            ("风险管理与行为纪律", "避免回撤失控与心理偏误，建立可复现交易纪律", "完成个人资产配置风控手册与回测检验清单", [
                ("凯利公式仓位管理", "在不确定赔率下兼顾复利增速与破产防护", "用半凯利公式计算不同胜率赔率下的安全仓位"),
                ("前景理论与损失厌恶", "识别处置效应与追涨杀跌的心理根源", "结合历史交易复盘写出三条反偏误执行规则"),
                ("Black-Scholes期权定价", "理解波动率交易与非对称风险对冲工具", "拆解期权内在价值、时间价值与 Vega 风险"),
            ]),
        ],
    },
    {
        "key": "neuroscience",
        "direction_key": "general",
        "goal_title": "系统脑科学与神经可塑性",
        "goal_desc": "从神经元电生理、记忆巩固回路到神经递质与睡眠稳态，理解大脑高效学习的生物学底层。",
        "material_title": "系统神经科学与学习可塑性导论",
        "chapters": [
            ("神经元电生理与突触传递", [
                ("动作电位与静息电位", "钠钾泵与全或无电信号传导", "mastered", 0.91, 5, False),
                ("突触可塑性与LTP", "长时程增强与高频刺激突触强化", "mastered", 0.89, 5, False),
                ("赫布学习定律", "共同激发的神经元彼此连接更紧密", "mastered", 0.93, 5, False),
                ("GABA与抑制性调控", "兴奋-抑制平衡与神经噪声过滤", "learning", 0.65, 2, False),
                ("髓鞘化与技能自动化", "少突胶质细胞包裹与传导提速", "mastered", 0.84, 4, False),
            ]),
            ("脑区功能与大尺度网络", [
                ("前额叶皮层(PFC)", "执行控制、工作记忆与目标维持", "mastered", 0.88, 4, False),
                ("海马体空间与情景编码", "索引新记忆并向皮层慢速迁移", "mastered", 0.86, 4, True),
                ("杏仁核情绪标记", "高唤醒情绪增强记忆编码强度", "needs_validation", 0.74, 3, False),
                ("基底神经节与习惯回路", "线索-惯常-奖赏的程序化固化", "mastered", 0.85, 4, False),
                ("默认模式网络(DMN)", "发散思维、自我参照与灵感孵化", "learning", 0.70, 3, False),
            ]),
            ("神经递质与动机系统", [
                ("多巴胺奖赏预测误差(RPE)", "超出预期的反馈驱动学习动机", "mastered", 0.90, 5, False),
                ("乙酰胆碱与注意力聚焦", "标记当前神经回路进入可塑状态", "learning", 0.68, 3, False),
                ("去甲肾上腺素与警觉度", "蓝斑核唤醒水平与倒U型专注曲线", "learning", 0.49, 2, True),
                ("血清素与情绪稳态", "满足感、冲动抑制与长期耐心", "learning", 0.61, 2, False),
                ("BDNF脑源性神经营养因子", "有氧运动与深度挑战促突触生长", "needs_validation", 0.76, 3, False),
            ]),
            ("睡眠架构与记忆重放", [
                ("慢波睡眠记忆重放", "海马尖波涟漪向新皮层离线巩固", "mastered", 0.87, 4, False),
                ("REM睡眠情绪整合", "远距离概念联想与情绪负荷剥离", "learning", 0.72, 3, False),
                ("突触修剪与稳态假说", "睡眠期弱连接下调以释放学习容量", "learning", 0.46, 2, False),
                ("昼夜节律与视交叉上核", "光照校准褪黑素与认知高峰窗口", "mastered", 0.84, 4, False),
                ("神经疲劳与腺苷累积", "清醒时长累积困意与咖啡因拮抗", "needs_validation", 0.78, 3, False),
            ]),
            ("认知网络与感官通路", [
                ("突显网络与执行控制网", "前脑岛在 DMN 与专注态间切换", "learning", 0.44, 1, True),
                ("视觉背侧与腹侧通路", "空间定位(Where)与物体识别(What)", "learning", 0.63, 2, False),
                ("布罗卡区与语言产出", "语法组织与工作记忆语音环路", "not_started", 0.0, 0, False),
                ("镜象神经元系统", "动作观察学习与社会共情基础", "pending", 0.0, 0, False),
                ("跨模态感官整合", "视听触多通道同步提升表征稳固度", "pending", 0.0, 0, False),
            ]),
            ("神经可塑性与预测大脑", [
                ("工作记忆神经持续放电", "前额叶集群同步维持在线信息", "learning", 0.51, 2, False),
                ("脑电波频段(Alpha/Theta/Gamma)", "神经振荡同步与跨区信息绑定", "learning", 0.47, 2, False),
                ("应激皮质醇与海马抑制", "慢性高压损害情景记忆提取与可塑性", "mastered", 0.83, 4, False),
                ("神经发生与海马齿状回", "成年期新神经元生成与模式分离", "not_started", 0.0, 0, False),
                ("预测编码大脑假说", "自上而下预测与自下而上误差修正", "pending", 0.0, 0, False),
            ]),
        ],
        "edges": [
            ("动作电位与静息电位", "突触可塑性与LTP", "prerequisite_of"),
            ("突触可塑性与LTP", "赫布学习定律", "prerequisite_of"),
            ("突触可塑性与LTP", "髓鞘化与技能自动化", "related_to"),
            ("海马体空间与情景编码", "慢波睡眠记忆重放", "prerequisite_of"),
            ("杏仁核情绪标记", "海马体空间与情景编码", "related_to"),
            ("前额叶皮层(PFC)", "工作记忆神经持续放电", "prerequisite_of"),
            ("前额叶皮层(PFC)", "突显网络与执行控制网", "prerequisite_of"),
            ("默认模式网络(DMN)", "突显网络与执行控制网", "related_to"),
            ("多巴胺奖赏预测误差(RPE)", "基底神经节与习惯回路", "prerequisite_of"),
            ("乙酰胆碱与注意力聚焦", "突触可塑性与LTP", "prerequisite_of"),
            ("去甲肾上腺素与警觉度", "乙酰胆碱与注意力聚焦", "related_to"),
            ("慢波睡眠记忆重放", "突触修剪与稳态假说", "related_to"),
            ("昼夜节律与视交叉上核", "慢波睡眠记忆重放", "prerequisite_of"),
            ("神经疲劳与腺苷累积", "昼夜节律与视交叉上核", "related_to"),
            ("应激皮质醇与海马抑制", "海马体空间与情景编码", "contradicts"),
            ("BDNF脑源性神经营养因子", "神经发生与海马齿状回", "prerequisite_of"),
            ("工作记忆神经持续放电", "脑电波频段(Alpha/Theta/Gamma)", "related_to"),
        ],
        "roadmap_stages": [
            ("突触可塑性与脑区回路", "理解神经信号传递与记忆编码解剖学基础", "能清晰绘制从突触 LTP 到海马-皮层巩固的路径图", [
                ("动作电位与静息电位", "神经系统信息编码的物理电化学起点", "解释静息电位维持与去极化阈值触发机制"),
                ("突触可塑性与LTP", "学习与记忆在细胞层面的核心机制", "说明 NMDA 受体作为巧合检测器的工作原理"),
                ("海马体空间与情景编码", "短期情景如何通过海马索引逐步皮层化", "区分海马编码受损与程序性记忆保留的临床现象"),
            ]),
            ("神经递质与睡眠巩固", "将多巴胺、乙酰胆碱与睡眠重放转化为学习节律", "结合个人作息制定基于神经节律的专注与睡眠方案", [
                ("多巴胺奖赏预测误差(RPE)", "为什么即时小反馈比遥远大目标更能维持动力", "用预测误差解释习惯养成与多巴胺透支现象"),
                ("慢波睡眠记忆重放", "为什么学后高质量睡眠比熬夜刷题提分更显著", "解释慢波尖波涟漪与新皮层突触巩固关系"),
                ("去甲肾上腺素与警觉度", "把专注状态稳定在最佳唤醒区间，避免焦虑过载", "说明蓝斑核唤醒水平与任务表现的倒 U 曲线"),
            ]),
            ("网络协同与预测大脑", "理解大尺度脑网络切换与预测编码统一框架", "能从脑科学角度剖析分心、疲劳与深度创造的切换机制", [
                ("默认模式网络(DMN)", "发散联想与离线孵化难题的神经温床", "说明散步或休息时灵感涌现的 DMN 机制"),
                ("突显网络与执行控制网", "大脑如何一键切入高强度专注态", "阐述前脑岛在执行网与默认网之间的切换开关作用"),
                ("工作记忆神经持续放电", "理解为何多任务切换会瞬间打断深度推理", "结合前额叶持续放电解释干扰清除与专注保护"),
            ]),
        ],
    },
    {
        "key": "cognitive",
        "direction_key": "general",
        "goal_title": "认知心理学与元认知学习法",
        "goal_desc": "掌握工作记忆、提取练习、认知负荷、双系统决策与刻意练习，把学习科学转化为可复用的个人方法论。",
        "material_title": "认知心理学与元认知学习系统",
        "chapters": [
            ("注意资源与工作记忆", [
                ("Baddeley工作记忆模型", "语音环路、视空间画板与中央执行", "mastered", 0.90, 5, False),
                ("认知负荷理论(内在/外在)", "降低无关负荷、释放图式建构带宽", "mastered", 0.92, 5, False),
                ("组块化(Chunking)压缩", "把零散元素压缩为高阶意义单元", "mastered", 0.89, 5, False),
                ("选择性注意与鸡尾酒会效应", "注意过滤瓶颈与显著线索捕获", "mastered", 0.85, 4, False),
                ("执行功能与抑制控制", "抵抗分心冲动与灵活切换规则", "needs_validation", 0.74, 3, False),
            ]),
            ("长时记忆编码与提取", [
                ("艾宾浩斯遗忘曲线", "遗忘先快后慢与最佳复习间隔窗口", "mastered", 0.94, 5, False),
                ("间隔效应(Spacing Effect)", "分散学习远胜考前集中填鸭", "mastered", 0.91, 5, False),
                ("测试效应与主动提取", "合书提取本身就是最强的记忆强化", "mastered", 0.93, 5, False),
                ("必要难度(Desirable Difficulties)", "短期吃力感换取长期提取强度", "needs_validation", 0.76, 3, True),
                ("精细加工与生成效应", "自己生成例子和问题远胜被动划线", "mastered", 0.86, 4, False),
            ]),
            ("心智模型与知识迁移", [
                ("图式理论与知识同化", "新知挂接到旧认知网络才真正长牢", "mastered", 0.87, 4, False),
                ("交错练习(Interleaving)", "混合不同题型迫使大脑练习策略判别", "learning", 0.68, 3, False),
                ("双编码理论(图文结合)", "语言与空间视觉双通道冗余编码", "mastered", 0.85, 4, False),
                ("近迁移与远迁移", "脱离表面情境抽取深层结构规律", "learning", 0.44, 2, True),
                ("类比推理与结构映射", "跨领域借用成熟模型加速理解新领域", "learning", 0.66, 3, False),
            ]),
            ("双系统决策与认知偏误", [
                ("系统1与系统2双加工", "直觉快思考与理性慢思考的分工", "mastered", 0.91, 5, False),
                ("确认偏误与可得性启发", "只寻找支持既有观点的片面证据", "mastered", 0.86, 4, False),
                ("锚定效应与框架效应", "初始参照点与措辞方式扭曲判断", "learning", 0.71, 3, False),
                ("邓宁-克鲁格效应", "低能力区反而高估自身掌握度", "needs_validation", 0.75, 3, False),
                ("概念转变与错误概念纠偏", "暴露直觉误区才能真正替换旧模型", "learning", 0.48, 2, False),
            ]),
            ("元认知监控与学习错觉", [
                ("流利度错觉(Fluency Illusion)", "把读得顺畅误当成已经独立掌握", "mastered", 0.90, 5, False),
                ("费曼技巧与解释深度错觉", "用白话讲清原理瞬间戳破假懂", "mastered", 0.89, 5, True),
                ("元认知判断(JOL)", "校准自我评估与真实测验成绩误差", "learning", 0.47, 2, False),
                ("前瞻性记忆与执行意图", "如果-那么触发计划大幅提升履约率", "learning", 0.69, 3, False),
                ("情境依赖记忆", "多环境变换练习提升提取鲁棒性", "pending", 0.0, 0, False),
            ]),
            ("刻意练习与心流系统", [
                ("心流状态与挑战技能平衡", "目标清晰、即时反馈与适度挑战区", "mastered", 0.88, 4, False),
                ("刻意练习与心理表征", "在舒适区边缘针对薄弱子技能拆解", "needs_validation", 0.77, 3, False),
                ("预测误差驱动学习", "先猜再看答案产生强纠偏信号", "learning", 0.70, 3, False),
                ("心理旋转与空间表征", "脑内视觉模拟操作复杂空间结构", "pending", 0.0, 0, False),
                ("具身认知假说", "身体动作与环境交互塑造抽象思维", "pending", 0.0, 0, False),
            ]),
        ],
        "edges": [
            ("Baddeley工作记忆模型", "认知负荷理论(内在/外在)", "prerequisite_of"),
            ("认知负荷理论(内在/外在)", "组块化(Chunking)压缩", "prerequisite_of"),
            ("艾宾浩斯遗忘曲线", "间隔效应(Spacing Effect)", "prerequisite_of"),
            ("间隔效应(Spacing Effect)", "必要难度(Desirable Difficulties)", "prerequisite_of"),
            ("测试效应与主动提取", "必要难度(Desirable Difficulties)", "prerequisite_of"),
            ("交错练习(Interleaving)", "必要难度(Desirable Difficulties)", "part_of"),
            ("图式理论与知识同化", "近迁移与远迁移", "prerequisite_of"),
            ("类比推理与结构映射", "近迁移与远迁移", "prerequisite_of"),
            ("双编码理论(图文结合)", "精细加工与生成效应", "related_to"),
            ("系统1与系统2双加工", "确认偏误与可得性启发", "prerequisite_of"),
            ("系统1与系统2双加工", "锚定效应与框架效应", "prerequisite_of"),
            ("流利度错觉(Fluency Illusion)", "费曼技巧与解释深度错觉", "related_to"),
            ("流利度错觉(Fluency Illusion)", "元认知判断(JOL)", "prerequisite_of"),
            ("邓宁-克鲁格效应", "元认知判断(JOL)", "related_to"),
            ("测试效应与主动提取", "预测误差驱动学习", "related_to"),
            ("心流状态与挑战技能平衡", "刻意练习与心理表征", "related_to"),
            ("组块化(Chunking)压缩", "刻意练习与心理表征", "prerequisite_of"),
            ("概念转变与错误概念纠偏", "预测误差驱动学习", "related_to"),
        ],
        "roadmap_stages": [
            ("工作记忆与记忆规律", "理解注意瓶颈与主动提取两大基石", "能用认知负荷与间隔提取重构一份复习计划", [
                ("认知负荷理论(内在/外在)", "防止一次塞入过多新概念导致学习崩盘", "拆分一份复杂资料的内在、外在与相关负荷"),
                ("组块化(Chunking)压缩", "高手与新手的本质差异在于组块层级", "将 15 个零散知识点重组为 3 个高阶心智模型"),
                ("测试效应与主动提取", "用输出和回忆替代重复划重点", "连续 3 天用合书白纸回忆检验复习留存率"),
            ]),
            ("元认知校准与反错觉", "识别“看懂了”的幻觉，建立客观自测习惯", "运用费曼讲解与 JOL 误差追踪揪出 3 个假懂概念", [
                ("流利度错觉(Fluency Illusion)", "识破重读笔记带来的虚假自信", "对比重读与闭卷自测的准确率差距"),
                ("费曼技巧与解释深度错觉", "把复杂概念讲给外行听，暴露卡壳跳步", "独立写出 300 字无术语原理解释并接受追问"),
                ("元认知判断(JOL)", "持续校准自信度与真实答对率的偏差", "做题前先打信心分，复盘高估错题原因"),
            ]),
            ("远迁移与刻意练习", "从学会单题跃迁到跨场景迁移与专业心理表征", "完成一次交错变式迁移测试与心理表征复盘", [
                ("必要难度(Desirable Difficulties)", "拥抱间隔、交错与延迟回忆带来的建设性吃力", "将连续刷同题型改造为跨章节交错训练"),
                ("近迁移与远迁移", "识别底层同构关系而非套表面模板", "把已学原理成功迁移到一个全新陌生场景"),
                ("刻意练习与心理表征", "拆解薄弱子技能并获取高质量即时反馈", "针对一项薄弱能力设计 2 周刻意练习反馈循环"),
            ]),
        ],
    },
]

# Cross-domain bridges that connect the 4 nebulae into one unified personal knowledge universe!
CROSS_DOMAIN_EDGES = [
    ("多巴胺奖赏预测误差(RPE)", "预测误差驱动学习", "related_to"),
    ("预测误差驱动学习", "Self-Reflection自我反思", "related_to"),
    ("前景理论与损失厌恶", "系统1与系统2双加工", "prerequisite_of"),
    ("杏仁核情绪标记", "前景理论与损失厌恶", "related_to"),
    ("组块化(Chunking)压缩", "文档语义切片(Chunking)", "related_to"),
    ("海马体空间与情景编码", "长期语义记忆(Episodic/Semantic)", "related_to"),
    ("Baddeley工作记忆模型", "工作记忆与摘要压缩", "related_to"),
    ("前额叶皮层(PFC)", "执行功能与抑制控制", "prerequisite_of"),
    ("预测编码大脑假说", "预测误差驱动学习", "related_to"),
    ("心流状态与挑战技能平衡", "去甲肾上腺素与警觉度", "related_to"),
]

POMODORO_TOPICS = {
    "agent": [
        "Tool Calling 权限边界与沙箱实现",
        "RAG 混合检索与 Cross-Encoder 重排实验",
        "Checkpoint 持久化断点恢复调试",
        "MCP 协议工具封装与 Schema 校验",
        "Agent 轨迹评测基准与金标构建",
        "ReAct 循环步数控制与反思纠偏",
        "工作记忆摘要压缩策略复盘",
        "流式输出 SSE 中断与取消链路测试",
    ],
    "finance": [
        "DCF 自由现金流折现敏感性建模",
        "现代投资组合有效前沿与夏普比率测算",
        "久期凸性与利率曲线倒挂案例分析",
        "ROE 杜邦三因子与 ROIC 护城河对比",
        "凯利公式仓位与最大回撤压力测试",
        "Black-Scholes 期权希腊字母与波动率微笑",
        "前景理论与投资行为偏误复盘",
        "美林时钟与股债性价比 ERP 数据梳理",
    ],
    "neuroscience": [
        "突触可塑性 LTP 与赫布学习精读",
        "海马体情景编码与慢波睡眠重放笔记",
        "多巴胺奖赏预测误差 RPE 论文摘录",
        "前额叶工作记忆与突显网络切换梳理",
        "昼夜节律、腺苷累积与高效专注节律",
        "去甲肾上腺素倒 U 曲线与压力皮质醇复盘",
        "BDNF 神经发生与髓鞘化机制整理",
        "脑电波频段与预测编码大脑假说思考",
    ],
    "cognitive": [
        "认知负荷理论与组块化知识重构",
        "间隔效应与主动提取练习法实验",
        "流利度错觉与费曼技巧无术语讲解",
        "系统 1 / 系统 2 认知偏误案例清单",
        "元认知 JOL 校准与高估错题复盘",
        "必要难度与交错练习题组设计",
        "近迁移与远迁移结构映射案例",
        "刻意练习心理表征与心流挑战区拆解",
    ],
}


async def seed_all() -> None:
    rng = random.Random(20261128)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    today = now.date()

    async with async_session_maker() as db:
        owner = await db.scalar(select(User).where(User.username == TARGET_USERNAME))
        if owner is None or int(owner.id) != TARGET_USER_ID:
            raise RuntimeError(f"Expected user {TARGET_USERNAME!r} with id={TARGET_USER_ID}, got {owner}")

        # Idempotency check
        existing_marker = await db.scalar(
            select(Material.id).where(
                Material.user_id == owner.id,
                Material.title == DOMAINS[0]["material_title"],
            )
        )
        if existing_marker is not None:
            print(f"Seed {SEED_TAG} already applied for user_id={owner.id}; skipping duplicate insert.")
            return

        concept_map: dict[str, Concept] = {}
        # Preload any existing concepts for this user to avoid unique constraint collisions
        existing_concepts = (await db.execute(select(Concept).where(Concept.user_id == owner.id))).scalars().all()
        for ec in existing_concepts:
            concept_map[ec.name_normalized] = ec

        domain_goals: dict[str, Goal] = {}
        domain_materials: dict[str, Material] = {}
        domain_chapters: dict[str, list[Chapter]] = {}

        counts = {
            "materials": 0,
            "chapters": 0,
            "concepts": 0,
            "edges": 0,
            "evidence": 0,
            "pomodoros": 0,
            "goals": 0,
            "roadmaps": 0,
            "tasks": 0,
            "notes": 0,
            "anki_cards": 0,
        }

        # 1. Create 4 Materials, 24 Chapters, 120 Concepts, Links, States, Direct Evidence, Notes, Anki
        for d_idx, dom in enumerate(DOMAINS):
            mat = Material(
                user_id=owner.id,
                title=dom["material_title"],
                file_type="md",
                content_status="extracted",
                content=f"# {dom['material_title']}\n\n{dom['goal_desc']}\n\n"
                + "\n".join(
                    f"## {ch_title}\n" + "\n".join(f"- **{cn}**：{cd}" for cn, cd, *_ in ch_concepts)
                    for ch_title, ch_concepts in dom["chapters"]
                ),
            )
            db.add(mat)
            await db.flush()
            domain_materials[dom["key"]] = mat
            counts["materials"] += 1

            goal = Goal(
                user_id=owner.id,
                material_id=mat.id,
                title=dom["goal_title"],
                description=dom["goal_desc"],
                target_level="能够独立拆解原理、落地实战并完成无提示迁移复测",
                deadline=today + timedelta(days=45 + d_idx * 15),
                status="active",
                plan_total_days=42,
                plan_study_days_per_week=5,
                plan_start_date=today - timedelta(days=18),
            )
            db.add(goal)
            await db.flush()
            domain_goals[dom["key"]] = goal
            counts["goals"] += 1

            ch_list: list[Chapter] = []
            for ch_idx, (ch_title, ch_concepts) in enumerate(dom["chapters"]):
                # Compute chapter average mastery from its confirmed concepts
                scored = [m for _, _, st, m, _, _ in ch_concepts if st not in ("not_started", "pending") and m > 0]
                ch_mastery = round(sum(scored) / len(scored), 2) if scored else 0.0
                ch = Chapter(
                    material_id=mat.id,
                    title=ch_title,
                    content="\n".join(f"- {cn}: {cd}" for cn, cd, *_ in ch_concepts),
                    order_index=ch_idx + 1,
                    mastery_level=ch_mastery,
                )
                db.add(ch)
                await db.flush()
                ch_list.append(ch)
                counts["chapters"] += 1

                # Add 4 rich Feynman notes per domain (first 4 chapters)
                if ch_idx < 4:
                    first_c = ch_concepts[0]
                    second_c = ch_concepts[1]
                    db.add(Note(
                        user_id=owner.id,
                        material_id=mat.id,
                        chapter_id=ch.id,
                        title=f"{ch_title} · 费曼精炼笔记",
                        content=(
                            f"### 核心直觉\n\n"
                            f"- **{first_c[0]}**：{first_c[1]}\n"
                            f"- **{second_c[0]}**：{second_c[1]}\n\n"
                            f"### 易错卡点与自测\n"
                            f"合上笔记后，尝试用不带术语的大白话解释「{first_c[0]}」如何支撑「{second_c[0]}」，并举出一个反例。"
                        ),
                        tags=f"{dom['key']},{ch_title},费曼笔记",
                        note_type="feynman",
                        created_at=now - timedelta(days=2 + d_idx * 3 + ch_idx * 2),
                        updated_at=now - timedelta(days=1 + ch_idx),
                    ))
                    counts["notes"] += 1

                # Add Anki cards (1 per chapter, 8 due today across 4 domains)
                c0_name, c0_desc, *_ = ch_concepts[0]
                due_offset = -1 if ch_idx < 2 else (ch_idx + 2)
                db.add(AnkiCard(
                    user_id=owner.id,
                    front=f"请不用翻资料，用自己的话解释「{c0_name}」的核心机制与常见误区？",
                    back=f"**核心要点**：{c0_desc}\n\n所属模块：{dom['material_title']} · {ch_title}",
                    source=dom["material_title"],
                    tags=f"{dom['key']},{ch_title}",
                    due_at=now + timedelta(days=due_offset),
                    interval_days=4 if ch_idx >= 2 else 1,
                    ease_factor=250,
                    repetitions=2 if ch_idx >= 2 else 1,
                    last_quality=4,
                    stability=3.2,
                    difficulty=4.8,
                    fsrs_state=2,
                    fsrs_step=0,
                    last_review_at=now - timedelta(days=3),
                ))
                counts["anki_cards"] += 1

                # Create Concepts, ConceptLinks, UserConceptState & Multi-dimension Direct Evidence
                for c_idx, (c_name, c_desc, st, mastery, dim_count, review_due) in enumerate(ch_concepts):
                    norm_name = _norm(c_name)
                    review_status = "pending" if st == "pending" else "confirmed"
                    if norm_name in concept_map:
                        concept = concept_map[norm_name]
                    else:
                        concept = Concept(
                            user_id=owner.id,
                            name=c_name,
                            name_normalized=norm_name,
                            description=c_desc,
                            mastery=mastery,
                            source="material" if review_status == "confirmed" else "ai_extracted",
                            review_status=review_status,
                            created_at=now - timedelta(days=28 - (ch_idx * 3)),
                            updated_at=now - timedelta(days=max(0, 12 - ch_idx * 2)),
                        )
                        db.add(concept)
                        await db.flush()
                        concept_map[norm_name] = concept
                        counts["concepts"] += 1

                    # Link concept to both material & chapter so Graph nebulae and Material Mastery Shelf light up
                    db.add(ConceptLink(
                        user_id=owner.id,
                        concept_id=concept.id,
                        target_type="material",
                        target_id=mat.id,
                        link_type="source",
                    ))
                    db.add(ConceptLink(
                        user_id=owner.id,
                        concept_id=concept.id,
                        target_type="chapter",
                        target_id=ch.id,
                        link_type="covers",
                    ))

                    # Evidence & UserConceptState for concepts with learning activity
                    has_activity = st in ("mastered", "needs_validation", "learning") and dim_count > 0
                    if has_activity:
                        # Create LearningEvent + LearnerEvidence across distinct days & dimensions
                        ev_days = [18 - ch_idx * 2, 11 - ch_idx, 5 - (c_idx % 4), 2, 1]
                        last_ev_id = None
                        last_ev_at = now - timedelta(days=2)
                        for k in range(dim_count):
                            dim = DIMENSIONS[k % len(DIMENSIONS)]
                            day_ago = max(0, ev_days[k % len(ev_days)])
                            obs_at = now - timedelta(days=day_ago, hours=(c_idx + k) % 8)
                            ev_type = "application" if dim in ("debugging", "independent_implementation") else ("explanation" if dim == "principle" else ("recall" if dim == "code_reading" else "answer"))
                            if st == "mastered":
                                score = round(min(0.98, max(0.84, mastery + rng.uniform(-0.04, 0.05))), 2)
                                independent = True
                                hint_used = False
                                reliability = 0.94
                            elif st == "needs_validation":
                                score = round(min(0.82, max(0.68, mastery + rng.uniform(-0.05, 0.05))), 2)
                                independent = k == 0
                                hint_used = k > 0
                                reliability = 0.82
                            else:
                                # learning / weak
                                score = round(min(0.72, max(0.32, mastery + rng.uniform(-0.08, 0.06))), 2)
                                independent = False
                                hint_used = True
                                reliability = 0.78

                            le_event = LearningEvent(
                                user_id=owner.id,
                                event_type="practice.submitted" if ev_type == "application" else "review.completed",
                                event_category="practice",
                                source="seed_multidomain",
                                dedupe_key=f"{SEED_TAG}:{owner.id}:{concept.id}:{dim}:{k}",
                                event_data={"concept": c_name, "dimension": dim, "score": score},
                                timestamp=obs_at,
                                duration=600,
                                material_id=mat.id,
                                chapter_id=ch.id,
                                goal_id=goal.id,
                            )
                            db.add(le_event)
                            await db.flush()

                            ev = LearnerEvidence(
                                user_id=owner.id,
                                concept_id=concept.id,
                                evidence_type=ev_type,
                                evidence_category="direct",
                                dimension=dim,
                                score=score,
                                reliability=reliability,
                                source_event_id=le_event.id,
                                source_type="practice_event" if ev_type == "application" else "review_attempt",
                                source_id=f"{SEED_TAG}:{concept.id}:{k}",
                                observed_at=obs_at,
                                model_version=LEARNER_MODEL_VERSION,
                                payload_version=1,
                                payload={
                                    "independent": independent,
                                    "hint_used": hint_used,
                                    "hint_count": 0 if not hint_used else 1,
                                    "topic": c_name,
                                },
                            )
                            db.add(ev)
                            last_ev_id = le_event.id
                            if obs_at > last_ev_at:
                                last_ev_at = obs_at
                            counts["evidence"] += 1

                        forgetting_risk = 0.76 if review_due else (0.64 if mastery < 0.55 else 0.18 if mastery >= 0.85 else 0.38)
                        next_rev = now - timedelta(days=2) if review_due else now + timedelta(days=10 if mastery >= 0.85 else 4)
                        db.add(UserConceptState(
                            user_id=owner.id,
                            concept_id=concept.id,
                            mastery_estimate=mastery,
                            confidence=0.90 if st == "mastered" else (0.76 if st == "needs_validation" else 0.65),
                            forgetting_risk=forgetting_risk,
                            mastery_dimensions={DIMENSIONS[i]: round(mastery, 2) for i in range(dim_count)},
                            common_error_type="边界条件容易遗漏" if mastery < 0.55 else None,
                            last_evidence_at=last_ev_at,
                            last_reviewed_at=last_ev_at,
                            next_review_at=next_rev,
                            source_event_id=last_ev_id,
                            reliability=0.90 if st == "mastered" else 0.78,
                            model_version="v2.2",
                            explanation_summary={
                                "basis": f"基于 {dim_count} 项直接练习与回忆记录综合推断",
                                "domain": dom["key"],
                            },
                            attempt_count=dim_count + 1,
                            correct_count=dim_count if mastery >= 0.65 else max(1, dim_count - 1),
                            hint_count=0 if st == "mastered" else 1,
                        ))

            domain_chapters[dom["key"]] = ch_list

            # Add 6 Goal Tasks per domain (1 pending today, 3 completed past, 2 upcoming)
            for t_i in range(6):
                ch_ref = ch_list[t_i % len(ch_list)]
                if t_i == 0:
                    t_date, t_status, t_comp = today, "pending", None
                    t_title = f"[{dom['goal_title'][:6]}] {ch_ref.title} · 深度巩固"
                elif t_i <= 3:
                    t_date = today - timedelta(days=t_i * 3)
                    t_status = "completed"
                    t_comp = now - timedelta(days=t_i * 3)
                    t_title = f"{ch_ref.title} · 原理拆解与自测"
                else:
                    t_date, t_status, t_comp = today + timedelta(days=t_i - 2), "pending", None
                    t_title = f"{ch_ref.title} · 实战迁移练习"
                db.add(Task(
                    goal_id=goal.id,
                    chapter_id=ch_ref.id,
                    title=t_title,
                    description=f"结合「{dom['material_title']}」进行主动回忆与实战演练。",
                    task_type="practice" if t_i % 2 == 0 else "learn",
                    planned_date=t_date,
                    status=t_status,
                    completed_at=t_comp,
                    estimated_minutes=25 if t_i % 2 == 0 else 45,
                    estimate_source="user",
                    planner_origin="manual",
                ))
                counts["tasks"] += 1

        # 2. Insert Domain Edges + Cross-Domain Nebula Bridges
        edge_seen: set[tuple[int, int, str]] = set()
        all_edges = [
            (a, b, etype, "confirmed")
            for dom in DOMAINS
            for a, b, etype in dom["edges"]
        ] + [
            (a, b, etype, "confirmed")
            for a, b, etype in CROSS_DOMAIN_EDGES
        ]
        for from_name, to_name, etype, status in all_edges:
            ca = concept_map.get(_norm(from_name))
            cb = concept_map.get(_norm(to_name))
            if not ca or not cb or ca.id == cb.id:
                continue
            ek = (int(ca.id), int(cb.id), etype)
            if ek in edge_seen:
                continue
            edge_seen.add(ek)
            # Pending concepts keep their incident edge as pending for realistic graph review UX
            eff_status = "pending" if (ca.review_status == "pending" or cb.review_status == "pending") else status
            db.add(ConceptEdge(
                user_id=owner.id,
                from_concept_id=ca.id,
                to_concept_id=cb.id,
                edge_type=etype,
                confidence=0.92 if eff_status == "confirmed" else 0.74,
                source="seed_multidomain",
                review_status=eff_status,
            ))
            counts["edges"] += 1

        await db.flush()

        # 3. Seed 134 Pomodoros across the past 30 days (including 4 completed today!)
        domain_keys = ["agent", "finance", "neuroscience", "cognitive"]
        peak_hours = [8, 9, 10, 14, 15, 16, 20, 21, 22]
        durations_pool = [25.0, 25.0, 35.0, 45.0, 45.0, 60.0, 90.0]

        # Past 29 days (day_ago = 1..29): 4~5 sessions per day => ~130 sessions
        for day_ago in range(29, 0, -1):
            base_day = now - timedelta(days=day_ago)
            is_weekend = base_day.weekday() >= 5
            sessions_today = 5 if is_weekend else (4 if day_ago % 3 != 0 else 5)
            chosen_hours = sorted(rng.sample(peak_hours, k=sessions_today))
            for s_idx, hr in enumerate(chosen_hours):
                dk = domain_keys[(day_ago + s_idx) % 4]
                topic = rng.choice(POMODORO_TOPICS[dk])
                planned = rng.choice(durations_pool)
                interrupted = (day_ago + s_idx) % 13 == 0
                actual = round(planned * rng.uniform(0.45, 0.75), 1) if interrupted else planned
                started = base_day.replace(hour=hr, minute=rng.randint(0, 25), second=0, microsecond=0)
                ended = started + timedelta(minutes=actual)
                db.add(Pomodoro(
                    user_id=owner.id,
                    task_name=topic,
                    duration=actual,
                    planned_duration=planned,
                    actual_duration=actual,
                    completed=not interrupted,
                    stop_reason="interrupted" if interrupted else None,
                    started_at=started,
                    ended_at=ended,
                    created_at=ended,
                    time_basis="utc",
                    record_origin="recorded",
                    note=f"领域：{dk}",
                ))
                counts["pomodoros"] += 1

        # Today: 4 fresh completed sessions (1 per domain) so "Today's Focus Seals" looks vivid immediately!
        today_specs = [
            ("agent", "Tool Calling 权限边界与沙箱实现", 45.0, 3.5),
            ("finance", "DCF 自由现金流折现敏感性建模", 25.0, 2.4),
            ("neuroscience", "海马体情景编码与慢波睡眠重放笔记", 35.0, 1.5),
            ("cognitive", "流利度错觉与费曼技巧无术语讲解", 25.0, 0.5),
        ]
        for dk, topic, dur, hours_ago in today_specs:
            ended = now - timedelta(hours=hours_ago)
            started = ended - timedelta(minutes=dur)
            db.add(Pomodoro(
                user_id=owner.id,
                task_name=topic,
                duration=dur,
                planned_duration=dur,
                actual_duration=dur,
                completed=True,
                started_at=started,
                ended_at=ended,
                created_at=ended,
                time_basis="recorded",
                record_origin="recorded",
                note=f"今日学习 · {dk}",
            ))
            counts["pomodoros"] += 1

        await db.commit()

        # 4. Create & Confirm official Roadmaps for all 4 Goals using native canvas service
        for dom in DOMAINS:
            goal = domain_goals[dom["key"]]
            outline_payload = {
                "stages": [
                    {
                        "title": st_title,
                        "objective": st_obj,
                        "exit_criteria": st_exit,
                        "nodes": [
                            {
                                "title": n_title,
                                "why": n_why,
                                "assessment_criteria": n_crit,
                                "required": True,
                            }
                            for n_title, n_why, n_crit in st_nodes
                        ],
                    }
                    for st_title, st_obj, st_exit, st_nodes in dom["roadmap_stages"]
                ]
            }
            draft = await import_canvas(
                db,
                owner.id,
                int(goal.id),
                json.dumps(outline_payload, ensure_ascii=False),
                direction_key=dom["direction_key"],
                use_ai_parse=False,
            )
            await confirm_draft(
                db,
                owner.id,
                int(draft["id"]),
                expected_revision=int(draft["revision"]),
                preview_hash=draft["preview_hash"],
                auto_shift_unlocked=True,
                direction_change_acknowledged=True,
            )
            counts["roadmaps"] += 1

        await db.commit()
        print("SEED_SUCCESS", json.dumps(counts, ensure_ascii=False))

    await close_db()


if __name__ == "__main__":
    asyncio.run(seed_all())
