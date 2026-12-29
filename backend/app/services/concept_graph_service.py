"""Canonical SQL concept identity, review, provenance and prerequisite gaps."""
from __future__ import annotations

import asyncio
import re
from typing import Any

from sqlalchemy import case, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.utils.utc import to_utc_iso
from app.models.concept import (
    Concept,
    ConceptAlias,
    ConceptAuditEvent,
    ConceptEdge,
    ConceptLink,
    ConceptSourceEvidence,
)
from app.models.learner_model import LearnerEvidence, ProjectionOutbox, UserConceptState
from app.models.material import Chapter, Material
from app.models.material_distillation import MaterialDistillation
from app.models.knowledge import ClaimConceptLink, EntityResolutionCandidate
from app.models.question import WrongQuestion
from app.models.retrieval import RetrievalProjection
from app.config import settings
from app.services.concept_service import (
    MAX_NAME_LENGTH,
    REVIEW_STATUSES,
    add_edge,
    creates_prerequisite_cycle,
    edge_pair_clause,
    get_concept_neighborhood,
    link_concept,
    normalize_concept_name,
    record_concept_source_evidence,
    upsert_concept,
)
from app.services.learner_model_service import recompute_concept_state


MAX_MATERIAL_CONCEPTS = 24
MAX_OUTLINE_FALLBACK_CONCEPTS = 16
MAX_DISTILLATION_CHAPTER_RELATED_EDGES = 15
_TERM = r"[A-Za-z\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff_+./ -]{1,58}"
_HEADING = re.compile(r"^#{1,6}\s+(?P<name>.{2,60}?)\s*#*\s*$", re.MULTILINE)
_KNOWLEDGE_POINT_HEADING = re.compile(
    r"^\s*(?:知识点|考点|核心概念|基本概念)[一二三四五六七八九十\d]+\s*[：:]\s*(?P<name>.{2,40}?)\s*$",
    re.MULTILINE,
)
_DEFINITION = re.compile(rf"^[ ]{{0,3}}(?:[-*]\s*)?(?P<name>{_TERM})\s*(?P<sep>[：:])\s*(?P<body>.{{4,240}})$", re.MULTILINE)
# Only treat bold text as a concept candidate when it introduces an explicit definition
# (prevents grabbing every bold emphasis word or inline code token in Markdown notes/READMEs).
_INLINE = re.compile(
    r"(?:^|\n)\s*(?:[-*•]\s*|\d+[.、)]\s*)?\*\*(?P<name>[A-Za-z\u4e00-\u9fff][^`*\n]{1,40}?)\*\*\s*(?:[：:]|是指|指的是|定义为)"
)
_ALIAS = re.compile(rf"(?P<name>{_TERM})\s*[（(](?P<alias>[^()（）\n]{{2,80}})[）)]")
_ARROW = re.compile(rf"(?P<first>{_TERM}?)\s*(?:→|->)\s*(?P<second>{_TERM})(?=$|[，。；;\n])")
_PREREQUISITE = re.compile(
    rf"(?P<first>{_TERM}?)\s*(?:是|为)\s*(?P<second>{_TERM}?)\s*(?:的)?(?:先修|前置)(?:知识|概念|条件)?"
)
_FENCED_CODE_BLOCK_RE = re.compile(
    r"^[ \t]*(```|~~~)[^\n]*\n[\s\S]*?(?:^[ \t]*\1[ \t]*$|\Z)",
    re.MULTILINE,
)
_SNAKE_CASE_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+$")
_LOWER_YAML_KEY_RE = re.compile(r"^[a-z][a-z0-9_-]{1,30}$")
_CODE_ALIAS_FRAGMENT_RE = re.compile(r"[`={}\[\]\"'<>]|->|=>|::|//|/\*")
_DISTILLED_PREFIX_PATTERNS = (
    re.compile(r"^[-*•·]+\s*"),
    re.compile(r"^[（(]\s*(?:[一二三四五六七八九十百]+|\d+)\s*[）)]\s*[:：.、\-–—·\s]*"),
    re.compile(r"^第\s*[一二三四五六七八九十百\d]+\s*[章节部分节讲课篇单元模块]\s*[:：.、\-–—·\s]*"),
    re.compile(
        r"^(?:范式|模块|阶段|专题|主题|部分|章节|小节|要点|知识点|概念|考点|核心概念|原理|方法|策略|机制|层次|层级|维度)"
        r"\s*[一二三四五六七八九十百\d]+\s*(?:[·•:：、.．\-–—]\s*|\s+)"
    ),
    re.compile(r"^\d+(?:\.\d+)*\s*(?:[.、．)）\-–—:：]\s*|\s+(?=[\u4e00-\u9fffA-Za-z]))"),
    re.compile(r"^[一二三四五六七八九十百]+\s*[、.．)）:：]\s*"),
)
_TRAILING_PARENS_ALIAS_RE = re.compile(r"^(?P<main>.+?)\s*[（(](?P<alias>[^()（）]{2,48})[）)]\s*$")
_ASCII_ALIAS_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_+./\- ]{1,47}$")
_CONCEPT_CHAIN_SPLIT_RE = re.compile(r"\s*(?:->|→|=>|⇒|⟶|—>)\s*")
_REQ_LEAD_VERB_RE = re.compile(r"^(?:先修|前置|需要|掌握|理解|了解|熟悉|具备|学习|先学|基于)\s*[:：]?\s*")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_BLOCK_MATH_RE = re.compile(r"\$\$[\s\S]*?\$\$")
_CJK_INLINE_MATH_RE = re.compile(r"(?<=[\u4e00-\u9fff])\$[^$\n]{1,200}\$(?=[\u4e00-\u9fff])")
_INLINE_MATH_RE = re.compile(r"\$[^$\n]{1,200}\$")

_LATEX_COMMAND_NOISE = frozenset({
    "cdot", "frac", "sqrt", "le", "ge", "leq", "geq", "neq", "pm", "mp", "times", "div",
    "forall", "exists", "in", "notin", "subset", "cup", "cap", "infty",
    "alpha", "beta", "gamma", "theta", "lambda", "sigma", "omega",
    "sum", "prod", "int", "lim", "log", "sin", "cos", "tan",
    "left", "right", "rightarrow", "leftarrow", "leftrightarrow", "to", "begin", "end", "matrix",
})

# Noise guardrails: keep exam/worksheet shells, choice stems, school headers, and broken fragments
# out of the Knowledge Graph candidate pool.
_CONCEPT_EXACT_NOISE = frozenset({
    "单选题", "多选题", "选择题", "填空题", "解答题", "判断题", "计算题", "证明题", "简答题",
    "综合题", "应用题", "压轴题", "基础题", "提高题", "拓展题", "参考答案", "答案", "解析",
    "详解", "点睛", "分析", "故选", "故答案", "故答案为", "答案是", "则有", "可得", "即",
    "因为", "所以", "综上", "综上所述", "由题意", "由题意得", "解得", "证明", "注意",
    "提示", "特别提醒", "课程标准", "学习目标", "思维导图", "知识清单", "核心素养",
    "综合素养", "能力提升", "基础巩固", "课后作业", "分层作业", "过关检测", "当堂检测",
    "课堂小结", "易错点", "所用时间", "使用管理费", "自然语言", "符号语言",
    # Document/study-workflow meta nouns & generic headings
    "入门", "评测", "范围", "目录", "分类目录", "总结", "小结", "前言", "序言", "后记",
    "附录", "参考", "参考文献", "背景", "目标", "概述", "简介", "说明", "备注", "练习",
    "作业", "测试", "考试", "复习", "预习", "笔记", "资料", "文档", "章节", "正文",
    "标题", "内容", "示例", "例子", "案例", "问题", "方法", "步骤", "流程", "工具",
    "设置", "配置", "环境", "版本", "模板", "注意事项", "使用说明", "快速开始",
    "本次状态", "环境与版本", "练习方式", "复习原则", "缺口清单", "每组题记录",
    "本次会话", "自测记录模板", "资料范围与来源", "练习层级", "本次材料", "本次范围",
    "开始可选", "多轮追问", "记录缺口", "用变式题复测", "每次只追问一项", "一次学习闭环",
    "既不充分也不必要条件", "独立补充与覆盖缺口", "可直接配对的学习输入", "按书籍章节查题",
    "给本地 AI 或检索程序", "如何与原书一起使用", "知识补充与易错前提",
    "目录骨架", "知识骨架", "内容骨架", "工具箱与核心范式", "实践方法论", "案例学习",
    "优化总结", "质量控制与长期维护", "面试补充与自测", "面试高频考点说明",
    "基础篇", "进阶篇", "实战篇", "入门篇", "高级篇", "导论篇", "原理篇",
    "前五章", "结语", "致谢", "参考资料", "延伸阅读", "拓展阅读", "课后习题", "课后练习",
    "章节小结", "本章小结", "本节小结", "本模块小结", "阶段小结", "知识小结", "全书总结",
    # Textbook / study-guide section markers & navigation headings
    "检验重点", "考核重点", "复习重点", "学习重点", "本章重点", "本节重点",
    "思考题", "复习题", "习题", "讨论题", "练习题", "问答题", "自测题", "课后题",
    "模块练习与验收", "练习与验收", "阶段验收", "学习验收",
    "阅读定位", "书籍对照", "原书对照", "章节对照", "教材对照",
    "下一模块", "上一模块", "下一章", "上一章", "下一节", "上一节", "本模块", "本章", "本节",
})
_CODE_KEYWORD_NOISE = frozenset({
    # Standalone programming language keywords / literals
    "if", "else", "elif", "elseif", "for", "while", "do", "return", "yield",
    "true", "false", "null", "none", "nil", "nan", "undefined",
    "def", "class", "import", "from", "export", "const", "let", "var",
    "try", "catch", "except", "finally", "throw", "raise",
    "break", "continue", "pass", "switch", "case", "default",
    "void", "public", "private", "protected", "static", "this", "self", "super",
    "print", "console", "stdout", "stderr",
    # Standalone URL protocols / host placeholders
    "http", "https", "ftp", "ftps", "ws", "wss", "www", "localhost", "mailto",
})
_FILE_FORMAT_NOISE = frozenset({
    "pdf", "doc", "docx", "ppt", "pptx", "xls", "xlsx", "csv", "tsv", "txt",
    "md", "markdown", "json", "yaml", "yml", "xml", "html", "css", "zip",
    "png", "jpg", "jpeg", "gif", "svg", "webp", "mp4", "mp3", "wav",
})
_FILENAME_EXT_RE = re.compile(
    r"\.(?:json|ya?ml|toml|xml|csv|tsv|md|txt|pdf|docx?|pptx?|xlsx?|py|ts|tsx|js|jsx|html|css|sql|sh|log|zip|png|jpe?g|gif|svg|webp|mp4|mp3)$",
    re.IGNORECASE,
)
_NUMBERED_OUTLINE_RE = re.compile(r"^\d+(?:\.\d+)*\s*[.、)\-]\s*")
_NUMBERED_LABEL_NOISE_RE = re.compile(
    r"^(?:简化|观察|结论|推论|发现|思考|讨论|补充|提示|注意|说明|步骤|阶段|情景|场景|案例|实例|示例|"
    r"练习|习题|问题|问答|任务|实验|尝试|版本|方案|方法|思路|要点|重点|难点|考点|模块|部分|章节|小节|"
    r"附录|图|表|式|公式|引理|定理|命题|性质|例子|例题|变式|题型|技巧|策略|原则|规则|建议|总结|小结|"
    r"启发|启示|感悟|体会|备注|注释)\s*[一二三四五六七八九十\d]+"
    r"(?:\s*[和与及、,，\-~～]\s*[一二三四五六七八九十\d]+)*"
    r"(?:的?(?:总结|小结|对比|分析|说明|解释|讨论|补充|验证|推导|证明|回顾))?$"
)
_CHAPTER_PART_NOISE_RE = re.compile(
    r"(?:"
    r"^[前后]?(?:[一二三四五六七八九十百\d]+|[几多若干])\s*(?:章|节|讲|篇|课|单元|部分)$|"
    r"^(?:[上下]一?|本)\s*(?:章|节|讲|篇|课|单元|模块|部分)$|"
    r"^(?:基础|入门|进阶|高级|实战|实践|提高|拓展|专题|综合|导论|绪论|原理|应用|理论|工程|算法|总结|复习|冲刺|开|上|中|下)篇(?:$|[\s\-–—])|"
    r"章节$|"
    r"(?:^|[\s\-–—])(?:动手学|从零开始|零基础|从入门到)"
    r")"
)
_VERB_OBJECT_TASK_NOISE_RE = re.compile(
    r"^(?:"
    r"维护|"
    r"部署(?!架构|策略|模式|拓扑)|"
    r"搭建|"
    r"构建(?!工具|系统|产物|缓存)|"
    r"调用(?!栈|约定|链|图|关系|开销)|"
    r"配置(?!中心|管理)|"
    r"排查|"
    r"走向|"
    r"掌握|"
    r"动手|"
    r"理解|"
    r"深入理解|深入浅出|玩转|搞懂|精通|学会|初探|浅谈|漫谈|聊聊|"
    r"编写|安装|卸载|修复|解决|实战|"
    r"利用|通过|采用|"
    r"将.{2,}(?:融入|引入|转化|转换|映射|部署|应用|结合|集成|接入|迁移|输入|输出|拆分|拆解|合并|封装|编译|打包|作为|视为|看作|转为|变为|放入|写入|加载|传递|送入|交由|交给)|"
    r"把.{2,}(?:融入|引入|转化|转换|映射|部署|应用|结合|集成|接入|迁移|输入|输出|拆分|拆解|合并|封装|编译|打包|作为|视为|看作|转为|变为|放入|写入|加载|传递|送入|交由|交给)|"
    r"学习(?:指南|路线|路径|计划|笔记|目标|方法|建议|顺序|闭环|输入|方式|习惯|心得|总结|大纲|手册|攻略|资源|资料)"
    r")"
)
_DECLARATIVE_PROSE_NOISE_RE = re.compile(
    r"(?:"
    r"可能会|可能出现|可能发生|可能导致|"
    r"不需要|无需|不必|不影响|不会影响|不改变|不会|不能|不是|没有|"
    r"落脚于|立足于|着眼于|取决于|源自于|归结于|归因于|受限于|得益于|侧重于|聚焦于|"
    r"出发构建|出发设计|出发推导|出发理解|从.{1,16}出发|"
    r"出现在|存在于|发生在|适用于|用于解决|可以用来|可以用于|能够|可以|"
    r"意味着|表明|说明了|证明了|体现了|反映了|决定了|导致了|引发了|带来了|"
    r"之所以|尽管|虽然|但是|然而|只要|只有|无论|不管|除非|否则|而且|并且|从而|进而|因而|于是|甚至|不仅|不但|反而|"
    r"(?:半小时|小时|分钟|秒钟|\d+\s*(?:秒|分钟|小时|天|周|月|年))内$"
    r")"
)
_CONCEPT_PREFIX_NOISE_RE = re.compile(
    r"^(?:"
    r"下列|那么|若|如果|已知|设|因为|所以|因此|由此|故(?:选|答案)?|则(?:有|下列)?|对于\s*[A-Za-z0-9]|"
    r"在.{0,8}上|甲|乙|丙|小明|小红|小华|小李|小王|小张|小刚|小强|[\u4e00-\u9fff]{1,2}老师|"
    r"某(?:工厂|公司|设备|商店|同学|班级|学校|公园|城市|人)|用该图形|中的|的(?:最大|最小|取值)|"
    r"不等式两边|同一个数|"
    r"本次|每组|每次|下面|以下|上面|以上|给|按|用|带着|检查|记录|开始|直接|可直接|"
    r"最终|最后|首先|其次|然后|接着|此外|总之|由此可见|"
    r"一种|一个|这个|这种|并将|另外|另一半|模板|五维|连接\.|"
    r"知识点[一二三四五六七八九十\d]+|性质\s*\d+|例\s*\d+|典例\s*\d+|变式\s*\d+|题型\s*\d+|"
    r"[A-Da-d]\s*(?:能力提升|综合素养|基础过关|巩固提升)|"
    r"第\s*[一二三四五六七八九十\d]+\s*(?:题|小题|问|讲|章|篇|节|步|轮|组)|小于等于|大于等于"
    r")"
)
_CONCEPT_SUFFIX_NOISE_RE = re.compile(
    r"(?:的是|一定成立的是|正确的是|错误的是|可以取到的是|的最小值(?:是|为)?|的最大值(?:是|为)?|"
    r"的取值范围(?:是|为)?|的关系(?:是|为)?|的年限为|可以是|思路是|写法为|表达为|表示为|"
    r"出来|使用它|一起使用|均适用|可选|记录|模板|清单|原则|方式|层级|目录|范围|状态|会话|"
    r"版本|来源|输入|查题|程序|复测|追问|评分|闭环|前提|缺口|易错题|"
    r"总结|小结|说明|指南|手册|攻略|教程|大纲|提纲|导读|导学|总览|概览|综述|自测|"
    r"(?:检验|考核|复习|学习|本章|本节|阶段)重点|"
    r"(?:思考|复习|讨论|练习|问答|拓展|自测|课后)题|"
    r"(?:练习与|阶段|学习|模块)验收|"
    r"(?:书籍|原书|章节|教材)对照|阅读定位|"
    r"(?:实践|学习|工程|复习|开发|面试|工作|教学|阅读|解题|落地|调优)方法论|"
    r"案例(?:学习|分析|实战|拆解|讲解|研读|复盘)|"
    r"(?:长期|日常|持续|线上|后期|运维)维护|"
    r"为|是|的|了|呢|吗|吧|啊|则有|故选|中学|附中|学校|实验中学|校考|期中|期末|月考|联考|模拟)$"
)
_CONCEPT_CONTAINS_NOISE_RE = re.compile(
    r"(?:_{2,}|（\s*）|\(\s*\)|\.{3,}|……|校考|期中|期末|月考|专题练习|阶段练习|高[一二三]|初[一二三]|"
    r"附属中学|实验中学|单选题|多选题|填空题|解答题|下列(?:选项|结论|不等式|说法|命题)|"
    r"一定成立|正确的是|错误的是|故选|故答案为|取值范围是|最大值是|最小值是|最大值为|最小值为|"
    r"(?:^面试|面试(?:补充|高频|考点|题|真题|指南|攻略|准备|技巧|复盘|总结|问答|八股|清单|模板|自测))|"
    r"(?:高频|核心|必考|常考|重点|易错)考点|考点(?:说明|总结|清单|汇总|梳理|解析)|自测|工具箱|"
    r"为什么|如何|怎么|怎样|是否|能否|能不能|可不可以|哪些|什么叫|什么是|多大|多少|均适用|用含字母)"
)
_ALIAS_NOISE_INNER_RE = re.compile(
    r"^(?:\s*|或.*|共\s*\d+\s*小题|[A-Da-d]|多选|单选|\d{4}\s*[春夏秋冬]?.*|全国|北京|上海|山东|广东|江苏|浙江|黑龙江|河南|河北|四川|湖南|湖北|.*(?:中学|期中|期末|校考|联考|练习|专题|解析|等价于|推出|涉及|周长|面积|速度|单价|如图|单位).*)$"
)


def is_valid_concept_candidate(name: str, *, from_alias: bool = False, alias_inner: str = "") -> bool:
    """Reject worksheet boilerplate, question stems, school names, workflow prose, task headings, and broken fragments."""
    clean = re.sub(r"\s+", " ", str(name or "")).strip(" -–—:：#.,，。；;()（）[]【】")
    if not (2 <= len(clean) <= 36):
        return False
    lower = clean.lower()
    if (
        clean in _CONCEPT_EXACT_NOISE
        or lower in _LATEX_COMMAND_NOISE
        or lower in _FILE_FORMAT_NOISE
        or lower in _CODE_KEYWORD_NOISE
        or lower.startswith("www.")
    ):
        return False
    if _FILENAME_EXT_RE.search(clean):
        return False
    if _NUMBERED_OUTLINE_RE.match(clean):
        return False
    if _NUMBERED_LABEL_NOISE_RE.match(clean):
        return False
    if re.fullmatch(r"[\d\s.\-+/*=<>|()（）\[\]【】_]+", clean):
        return False
    # Reject raw markdown image/formula/code/bold, colons inside headings/templates, or spaced title dashes
    if (
        "![" in clean
        or "$" in clean
        or "\\" in clean
        or "|" in clean
        or "：" in clean
        or ":" in clean
        or "`" in clean
        or "**" in clean
    ):
        return False
    if re.search(r"\s[–—]\s", clean):
        return False
    if re.fullmatch(r"[A-Za-z]\s*[-+*/=<>]\s*[A-Za-z0-9]?", clean):
        return False
    if re.search(r"(?<!\+)[+\-*/=<>]$", clean):
        return False
    if re.fullmatch(r"(?:le|ge|leq|geq|neq|lt|gt|eq)\s*[-+]?\d+(?:\.\d+)?", clean, re.IGNORECASE):
        return False
    # Tighter max length for CJK names (long CJK strings are prose sentences/thesis claims, not concepts)
    cjk_count = len(re.findall(r"[\u4e00-\u9fff]", clean))
    if cjk_count > 16:
        return False
    if cjk_count >= 12 and re.search(r"[\u4e00-\u9fff]\s+[\u4e00-\u9fff]", clean):
        return False
    # Reject multi-topic compound outline headings like "KV Cache、量化与上下文预算"
    if "、" in clean and ("与" in clean or "和" in clean or "及" in clean or clean.count("、") >= 2):
        return False
    if _CHAPTER_PART_NOISE_RE.search(clean):
        return False
    if _VERB_OBJECT_TASK_NOISE_RE.search(clean):
        return False
    if (clean.startswith("将") or clean.startswith("把")) and len(clean) >= 5:
        return False
    if _DECLARATIVE_PROSE_NOISE_RE.search(clean):
        return False
    if _CONCEPT_PREFIX_NOISE_RE.search(clean):
        return False
    if _CONCEPT_SUFFIX_NOISE_RE.search(clean):
        return False
    if _CONCEPT_CONTAINS_NOISE_RE.search(clean):
        return False
    # Reject natural sentences with clause punctuation
    if any(p in clean for p in ("，", "。", "？", "?", "！", "!", "；", ";")):
        return False
    if from_alias:
        inner = (alias_inner or "").strip()
        if not inner or len(inner) < 2 or _ALIAS_NOISE_INNER_RE.match(inner):
            return False
    return True


async def _enqueue_concept_projection(
    db: AsyncSession,
    *,
    user_id: int,
    concept_id: int,
) -> None:
    if not settings.KNOWLEDGE_V2_ENABLED:
        return
    from app.services.knowledge_projection_service import enqueue_knowledge_object_projection

    await enqueue_knowledge_object_projection(
        db,
        user_id=int(user_id),
        object_type="concept",
        object_id=int(concept_id),
    )


async def _enqueue_concept_projection_delete(
    db: AsyncSession,
    *,
    user_id: int,
    concept_id: int,
) -> None:
    if not settings.KNOWLEDGE_V2_ENABLED:
        return
    from app.services.knowledge_projection_service import enqueue_knowledge_projection_delete

    await enqueue_knowledge_projection_delete(
        db,
        user_id=int(user_id),
        object_type="concept",
        object_id=int(concept_id),
    )


async def _owned_concept(db: AsyncSession, user_id: int, concept_id: int) -> Concept:
    concept = await db.scalar(select(Concept).where(Concept.id == int(concept_id), Concept.user_id == int(user_id)))
    if concept is None:
        raise LookupError("概念不存在")
    return concept


async def _audit(
    db: AsyncSession,
    user_id: int,
    concept_id: int | None,
    operation: str,
    *,
    payload: dict[str, Any] | None = None,
    actor: str = "user",
) -> None:
    db.add(
        ConceptAuditEvent(
            user_id=int(user_id),
            concept_id=(int(concept_id) if concept_id is not None else None),
            operation=str(operation)[:40],
            actor=str(actor)[:30],
            payload=dict(payload or {}),
        )
    )
    await db.flush()


async def add_concept_alias(
    db: AsyncSession,
    user_id: int,
    concept_id: int,
    alias: str,
    *,
    source: str = "manual",
    audit: bool = True,
) -> dict[str, Any]:
    concept = await _owned_concept(db, user_id, concept_id)
    clean_alias = re.sub(r"\s+", " ", str(alias or "")).strip()[:120]
    normalized = normalize_concept_name(clean_alias)
    if len(normalized) < 2:
        raise ValueError("概念别名至少需要两个字符")
    if normalized == concept.name_normalized:
        return {"alias": concept.name, "concept_id": int(concept.id), "created": False}
    other_concept = await db.scalar(
        select(Concept.id).where(Concept.user_id == user_id, Concept.name_normalized == normalized)
    )
    if other_concept is not None and int(other_concept) != int(concept.id):
        raise ValueError("该名称已属于另一个概念，请先合并概念")
    existing = await db.scalar(
        select(ConceptAlias).where(ConceptAlias.user_id == user_id, ConceptAlias.alias_normalized == normalized)
    )
    if existing is not None:
        if int(existing.concept_id) != int(concept.id):
            raise ValueError("该别名已属于另一个概念")
        return {"id": int(existing.id), "alias": existing.alias, "concept_id": int(concept.id), "created": False}
    row = ConceptAlias(
        user_id=int(user_id), concept_id=int(concept.id), alias=clean_alias,
        alias_normalized=normalized, source=str(source)[:40],
    )
    db.add(row)
    await db.flush()
    if audit:
        await _audit(db, user_id, int(concept.id), "alias_added", payload={"alias": clean_alias, "source": source})
    await _enqueue_concept_projection(
        db,
        user_id=int(user_id),
        concept_id=int(concept.id),
    )
    return {"id": int(row.id), "alias": row.alias, "concept_id": int(concept.id), "created": True}


async def rename_concept(
    db: AsyncSession,
    user_id: int,
    concept_id: int,
    *,
    name: str,
    description: str | None = None,
) -> dict[str, Any]:
    concept = await _owned_concept(db, user_id, concept_id)
    clean_name = re.sub(r"\s+", " ", str(name or "")).strip()[:MAX_NAME_LENGTH]
    normalized = normalize_concept_name(clean_name)
    if len(normalized) < 2:
        raise ValueError("概念名称至少需要两个字符")
    other = await db.scalar(
        select(Concept.id).where(
            Concept.user_id == user_id, Concept.name_normalized == normalized, Concept.id != int(concept.id),
        )
    )
    if other is not None:
        raise ValueError("该名称已属于另一个概念，请使用合并操作")
    conflicting_alias = await db.scalar(
        select(ConceptAlias).where(ConceptAlias.user_id == user_id, ConceptAlias.alias_normalized == normalized)
    )
    if conflicting_alias is not None and int(conflicting_alias.concept_id) != int(concept.id):
        raise ValueError("该名称已是另一个概念的别名")
    if conflicting_alias is not None:
        await db.delete(conflicting_alias)
        await db.flush()
    previous_name = concept.name
    concept.name = clean_name
    concept.name_normalized = normalized
    if description is not None:
        concept.description = str(description).strip()[:500] or None
    await db.flush()
    if normalize_concept_name(previous_name) != normalized:
        await add_concept_alias(db, user_id, int(concept.id), previous_name, source="rename", audit=False)
    await _audit(
        db, user_id, int(concept.id), "renamed", payload={"previous_name": previous_name, "name": clean_name},
    )
    await _enqueue_concept_projection(
        db,
        user_id=int(user_id),
        concept_id=int(concept.id),
    )
    return await get_concept_detail(db, user_id, int(concept.id))


async def _source_version(db: AsyncSession, user_id: int, material_id: int) -> int:
    version = await db.scalar(
        select(func.max(RetrievalProjection.source_version)).where(
            RetrievalProjection.user_id == int(user_id),
            RetrievalProjection.source_type == "material",
            RetrievalProjection.source_id == int(material_id),
        )
    )
    return max(1, int(version or 1))


def _is_clean_distilled_alias(inner: str) -> bool:
    alias = re.sub(r"\s+", " ", str(inner or "")).strip()
    if not (2 <= len(alias) <= 48):
        return False
    if any(p in alias for p in ("，", ",", "。", "；", ";", "？", "?", "！", "!", "：", ":")):
        return False
    if _CODE_ALIAS_FRAGMENT_RE.search(alias) or _SNAKE_CASE_KEY_RE.fullmatch(alias):
        return False
    if _ALIAS_NOISE_INNER_RE.match(alias):
        return False
    lower = alias.lower()
    if lower in _CODE_KEYWORD_NOISE or lower in _FILE_FORMAT_NOISE or lower in _LATEX_COMMAND_NOISE:
        return False
    if _ASCII_ALIAS_RE.fullmatch(alias):
        return True
    return is_valid_concept_candidate(alias)


def _normalize_distilled_concept_name(raw_title: str) -> tuple[str, str | None]:
    """Normalize a distilled concept title into ``(clean_name, optional_alias)``."""
    text = re.sub(r"\s+", " ", str(raw_title or "")).strip()
    if not text:
        return "", None
    for _ in range(4):
        prev = text
        for pattern in _DISTILLED_PREFIX_PATTERNS:
            text = pattern.sub("", text).strip()
        if text == prev:
            break
    alias: str | None = None
    paren_match = _TRAILING_PARENS_ALIAS_RE.match(text)
    if paren_match:
        main_part = paren_match.group("main").strip()
        inner_part = re.sub(r"\s+", " ", paren_match.group("alias")).strip()
        if main_part:
            text = main_part
            if _is_clean_distilled_alias(inner_part):
                alias = inner_part
    name = re.sub(r"\s+", " ", text).strip(" -–—:：#.,，。；;·•()（）[]【】\"'“”‘’")[:MAX_NAME_LENGTH]
    if not is_valid_concept_candidate(name):
        return "", None
    if alias is not None and normalize_concept_name(alias) == normalize_concept_name(name):
        alias = None
    return name, alias


async def _find_existing_concept_any_status(
    db: AsyncSession,
    user_id: int,
    normalized_name: str,
) -> Concept | None:
    """Look up an existing owned concept by canonical name or alias across all review statuses."""
    uid = int(user_id)
    existing = await db.scalar(
        select(Concept).where(
            Concept.user_id == uid,
            Concept.name_normalized == normalized_name,
        )
    )
    if existing is not None:
        return existing
    return await db.scalar(
        select(Concept)
        .join(ConceptAlias, ConceptAlias.concept_id == Concept.id)
        .where(
            Concept.user_id == uid,
            ConceptAlias.user_id == uid,
            ConceptAlias.alias_normalized == normalized_name,
        )
    )


def _match_existing_concept_ids(
    raw_text: str,
    *,
    primary_by_norm: dict[str, int],
    primary_alias_by_norm: dict[str, int],
    secondary_by_norm: dict[str, int] | None = None,
    secondary_alias_by_norm: dict[str, int] | None = None,
    exclude_id: int | None = None,
    max_matches: int = 2,
) -> list[int]:
    """Match a prerequisite/chain text strictly against existing non-rejected concepts."""
    raw = str(raw_text or "").strip()
    if not raw:
        return []
    lookup_maps = [primary_by_norm, primary_alias_by_norm]
    if secondary_by_norm:
        lookup_maps.append(secondary_by_norm)
    if secondary_alias_by_norm:
        lookup_maps.append(secondary_alias_by_norm)

    exact_candidates: list[str] = []
    raw_norm = normalize_concept_name(raw)
    if len(raw_norm) >= 2:
        exact_candidates.append(raw_norm)
    stripped_req = _REQ_LEAD_VERB_RE.sub("", raw).strip()
    stripped_norm = normalize_concept_name(stripped_req)
    if len(stripped_norm) >= 2 and stripped_norm not in exact_candidates:
        exact_candidates.append(stripped_norm)
    cleaned_name, cleaned_alias = _normalize_distilled_concept_name(stripped_req or raw)
    for part in (cleaned_name, cleaned_alias):
        if part:
            pnorm = normalize_concept_name(part)
            if len(pnorm) >= 2 and pnorm not in exact_candidates:
                exact_candidates.append(pnorm)

    for cand in exact_candidates:
        for table in lookup_maps:
            cid = table.get(cand)
            if cid is not None and cid != exclude_id:
                return [cid]

    if len(raw_norm) < 2:
        return []
    found: list[int] = []
    seen_cids: set[int] = set()
    for table in lookup_maps:
        for key in sorted(table.keys(), key=len, reverse=True):
            if len(key) < 2:
                continue
            cid = table[key]
            if cid == exclude_id or cid in seen_cids:
                continue
            if key.isascii():
                if not re.search(rf"(?<![a-z0-9]){re.escape(key)}(?![a-z0-9])", raw_norm):
                    continue
            else:
                if key not in raw_norm:
                    continue
            seen_cids.add(cid)
            found.append(cid)
            if len(found) >= max_matches:
                return found
    return found


async def _upsert_distilled_concept_protected(
    db: AsyncSession,
    *,
    user_id: int,
    clean_name: str,
    description: str,
    distillation: MaterialDistillation,
) -> tuple[Concept | None, bool]:
    """Create or confirm a concept from distillation while strictly protecting rejected rows and user edits."""
    uid = int(user_id)
    norm = normalize_concept_name(clean_name)
    if len(norm) < 2:
        return None, False
    existing = await _find_existing_concept_any_status(db, uid, norm)
    if existing is not None:
        if existing.review_status == "rejected":
            return None, True
        if existing.review_status == "pending":
            existing.review_status = "confirmed"
            if description and not (existing.description or "").strip():
                existing.description = description[:500]
            await db.flush()
            await _audit(
                db,
                uid,
                int(existing.id),
                "distillation_confirmed",
                actor="distillation",
                payload={
                    "distillation_id": int(distillation.id),
                    "material_id": int(distillation.material_id),
                    "scope": str(distillation.scope),
                },
            )
            return existing, False
        if description and not (existing.description or "").strip():
            existing.description = description[:500]
            await db.flush()
        return existing, False

    concept = await upsert_concept(
        db,
        uid,
        clean_name,
        description=(description[:500] if description else None),
        source="distillation",
        review_status="confirmed",
    )
    return concept, False


async def sync_distillation_to_concept_graph(
    db: AsyncSession,
    user_id: int,
    distillation: MaterialDistillation,
) -> dict[str, int]:
    """Tier 1: Synchronize verified Distillation v2 concepts and relations into the Knowledge Graph (0 LLM calls)."""
    if (
        distillation is None
        or str(distillation.status or "") not in ("auto_verified", "human_confirmed")
        or str(distillation.scope or "") not in ("chapter", "document", "book")
        or not isinstance(distillation.payload_json, dict)
    ):
        return {"concepts_synced": 0, "edges_added": 0, "skipped_rejected": 0}

    uid = int(user_id)
    material_id = int(distillation.material_id)
    chapter_id = int(distillation.chapter_id) if distillation.chapter_id is not None else None
    payload = distillation.payload_json
    version = await _source_version(db, uid, material_id)

    concepts_synced = 0
    edges_added = 0
    skipped_rejected = 0

    if distillation.scope in ("chapter", "document"):
        raw_concepts = payload.get("concepts") if isinstance(payload.get("concepts"), list) else []
        synced_records: list[tuple[Concept, list[str]]] = []
        synced_ids: list[int] = []
        seen_synced_ids: set[int] = set()

        for item in raw_concepts:
            if not isinstance(item, dict):
                continue
            clean_name, alias = _normalize_distilled_concept_name(str(item.get("title") or ""))
            if not clean_name:
                continue
            desc = (str(item.get("core_intuition") or "").strip() or str(item.get("supports") or "").strip())[:300]
            quote = (str(item.get("quote") or "").strip() or desc or clean_name)[:280]
            concept, was_rejected = await _upsert_distilled_concept_protected(
                db,
                user_id=uid,
                clean_name=clean_name,
                description=desc,
                distillation=distillation,
            )
            if was_rejected:
                skipped_rejected += 1
                continue
            if concept is None:
                continue
            cid = int(concept.id)
            if cid not in seen_synced_ids:
                seen_synced_ids.add(cid)
                synced_ids.append(cid)
                concepts_synced += 1
            reqs = (
                [str(r).strip() for r in item.get("requires") if str(r).strip()]
                if isinstance(item.get("requires"), list)
                else []
            )
            synced_records.append((concept, reqs))

            await link_concept(db, uid, cid, "material", material_id)
            if chapter_id is not None:
                await link_concept(db, uid, cid, "chapter", chapter_id)
            await record_concept_source_evidence(
                db,
                uid,
                cid,
                source_type="material",
                source_id=material_id,
                source_version=version,
                excerpt=quote,
                confidence=0.90,
                review_status="confirmed",
            )
            if alias:
                try:
                    await add_concept_alias(db, uid, cid, alias, source="distillation", audit=False)
                except ValueError:
                    pass
            await _enqueue_concept_projection(db, user_id=uid, concept_id=cid)

        # Build non-rejected lookup maps for verified prerequisite matching (NEVER create nodes from raw requires text)
        known_rows = list(
            (
                await db.execute(
                    select(Concept.id, Concept.name_normalized).where(
                        Concept.user_id == uid,
                        Concept.review_status != "rejected",
                    )
                )
            ).all()
        )
        known_by_norm = {str(norm): int(cid) for cid, norm in known_rows if norm}
        alias_rows = list(
            (
                await db.execute(
                    select(ConceptAlias.alias_normalized, ConceptAlias.concept_id)
                    .join(Concept, Concept.id == ConceptAlias.concept_id)
                    .where(
                        ConceptAlias.user_id == uid,
                        Concept.user_id == uid,
                        Concept.review_status != "rejected",
                    )
                )
            ).all()
        )
        alias_by_norm = {str(norm): int(cid) for norm, cid in alias_rows if norm}

        for concept, reqs in synced_records:
            target_cid = int(concept.id)
            for req_str in reqs:
                matched_ids = _match_existing_concept_ids(
                    req_str,
                    primary_by_norm=known_by_norm,
                    primary_alias_by_norm=alias_by_norm,
                    exclude_id=target_cid,
                )
                for req_cid in matched_ids:
                    if await add_edge(
                        db,
                        uid,
                        req_cid,
                        target_cid,
                        "prerequisite_of",
                        confidence=0.82,
                        source="distillation",
                        review_status="confirmed",
                    ):
                        edges_added += 1

        if len(synced_ids) >= 2:
            related_added = 0
            for idx in range(len(synced_ids) - 1):
                if related_added >= MAX_DISTILLATION_CHAPTER_RELATED_EDGES:
                    break
                if await add_edge(
                    db,
                    uid,
                    synced_ids[idx],
                    synced_ids[idx + 1],
                    "related_to",
                    confidence=0.72,
                    source="distillation",
                    review_status="confirmed",
                ):
                    edges_added += 1
                    related_added += 1

        return {
            "concepts_synced": concepts_synced,
            "edges_added": edges_added,
            "skipped_rejected": skipped_rejected,
        }

    # scope == "book": sync clean valid mental_models and connect concept_chain via prerequisite_of
    raw_models = payload.get("mental_models") if isinstance(payload.get("mental_models"), list) else []
    seen_book_cids: set[int] = set()
    for mm in raw_models:
        if not isinstance(mm, dict):
            continue
        clean_name, alias = _normalize_distilled_concept_name(str(mm.get("name") or ""))
        if not clean_name:
            continue
        desc = str(mm.get("mechanism") or "").strip()[:300]
        concept, was_rejected = await _upsert_distilled_concept_protected(
            db,
            user_id=uid,
            clean_name=clean_name,
            description=desc,
            distillation=distillation,
        )
        if was_rejected:
            skipped_rejected += 1
            continue
        if concept is None:
            continue
        cid = int(concept.id)
        if cid not in seen_book_cids:
            seen_book_cids.add(cid)
            concepts_synced += 1
        await link_concept(db, uid, cid, "material", material_id)
        await record_concept_source_evidence(
            db,
            uid,
            cid,
            source_type="material",
            source_id=material_id,
            source_version=version,
            excerpt=(desc or clean_name)[:280],
            confidence=0.90,
            review_status="confirmed",
        )
        if alias:
            try:
                await add_concept_alias(db, uid, cid, alias, source="distillation", audit=False)
            except ValueError:
                pass
        await _enqueue_concept_projection(db, user_id=uid, concept_id=cid)

    chapter_ids = list(
        (
            await db.execute(
                select(Chapter.id).where(Chapter.material_id == material_id)
            )
        ).scalars().all()
    )
    mat_cid_set: set[int] = set(seen_book_cids)
    mat_link_cids = list(
        (
            await db.execute(
                select(ConceptLink.concept_id).where(
                    ConceptLink.user_id == uid,
                    or_(
                        (ConceptLink.target_type == "material") & (ConceptLink.target_id == material_id),
                        (
                            (ConceptLink.target_type == "chapter") & ConceptLink.target_id.in_(chapter_ids)
                            if chapter_ids
                            else False
                        ),
                    ),
                )
            )
        ).scalars().all()
    )
    mat_cid_set.update(int(c) for c in mat_link_cids)
    ev_cids = list(
        (
            await db.execute(
                select(ConceptSourceEvidence.concept_id).where(
                    ConceptSourceEvidence.user_id == uid,
                    ConceptSourceEvidence.source_type == "material",
                    ConceptSourceEvidence.source_id == material_id,
                )
            )
        ).scalars().all()
    )
    mat_cid_set.update(int(c) for c in ev_cids)

    all_concept_rows = list(
        (
            await db.execute(
                select(Concept.id, Concept.name_normalized, Concept.review_status).where(
                    Concept.user_id == uid,
                )
            )
        ).all()
    )
    user_by_norm: dict[str, int] = {}
    mat_by_norm: dict[str, int] = {}
    rejected_ids: set[int] = set()
    rejected_norms: set[str] = set()
    for cid_val, norm_val, status_val in all_concept_rows:
        if not norm_val:
            continue
        cid_int = int(cid_val)
        norm_str = str(norm_val)
        if status_val == "rejected":
            rejected_ids.add(cid_int)
            rejected_norms.add(norm_str)
            continue
        user_by_norm[norm_str] = cid_int
        if cid_int in mat_cid_set:
            mat_by_norm[norm_str] = cid_int

    all_alias_rows = list(
        (
            await db.execute(
                select(ConceptAlias.alias_normalized, ConceptAlias.concept_id).where(
                    ConceptAlias.user_id == uid,
                )
            )
        ).all()
    )
    user_alias_by_norm: dict[str, int] = {}
    mat_alias_by_norm: dict[str, int] = {}
    for norm_val, cid_val in all_alias_rows:
        if not norm_val:
            continue
        cid_int = int(cid_val)
        norm_str = str(norm_val)
        if cid_int in rejected_ids:
            rejected_norms.add(norm_str)
            continue
        user_alias_by_norm[norm_str] = cid_int
        if cid_int in mat_cid_set:
            mat_alias_by_norm[norm_str] = cid_int

    raw_chain = payload.get("concept_chain") if isinstance(payload.get("concept_chain"), list) else []
    chains_to_link: list[list[str]] = []
    plain_steps: list[str] = []
    for entry in raw_chain:
        entry_text = str(entry or "").strip()
        if not entry_text:
            continue
        if _CONCEPT_CHAIN_SPLIT_RE.search(entry_text):
            steps = [part.strip() for part in _CONCEPT_CHAIN_SPLIT_RE.split(entry_text) if part.strip()]
            if len(steps) >= 2:
                chains_to_link.append(steps)
        else:
            plain_steps.append(entry_text)
    if len(plain_steps) >= 2:
        chains_to_link.append(plain_steps)

    for steps in chains_to_link:
        resolved_ids: list[int] = []
        for step in steps:
            step_norm = normalize_concept_name(step)
            cleaned_step, _ = _normalize_distilled_concept_name(step)
            cleaned_step_norm = normalize_concept_name(cleaned_step) if cleaned_step else ""
            if step_norm in rejected_norms or (cleaned_step_norm and cleaned_step_norm in rejected_norms):
                skipped_rejected += 1
                continue
            matched = _match_existing_concept_ids(
                step,
                primary_by_norm=mat_by_norm,
                primary_alias_by_norm=mat_alias_by_norm,
                secondary_by_norm=user_by_norm,
                secondary_alias_by_norm=user_alias_by_norm,
                max_matches=1,
            )
            if matched:
                cid = matched[0]
                if not resolved_ids or resolved_ids[-1] != cid:
                    resolved_ids.append(cid)
        for idx in range(len(resolved_ids) - 1):
            src_cid, dst_cid = resolved_ids[idx], resolved_ids[idx + 1]
            if src_cid == dst_cid:
                continue
            if await add_edge(
                db,
                uid,
                src_cid,
                dst_cid,
                "prerequisite_of",
                confidence=0.85,
                source="distillation",
                review_status="confirmed",
            ):
                edges_added += 1

    return {
        "concepts_synced": concepts_synced,
        "edges_added": edges_added,
        "skipped_rejected": skipped_rejected,
    }


async def backfill_distilled_concepts_for_material(
    db: AsyncSession,
    user_id: int,
    material_id: int,
) -> dict[str, int]:
    """Synchronize all active distillations (document -> chapter -> book, preferring v2) for a material."""
    uid = int(user_id)
    mid = int(material_id)
    rows = list(
        (
            await db.execute(
                select(MaterialDistillation)
                .where(
                    MaterialDistillation.user_id == uid,
                    MaterialDistillation.material_id == mid,
                    MaterialDistillation.status.in_(("auto_verified", "human_confirmed")),
                    MaterialDistillation.scope.in_(("chapter", "document", "book")),
                )
                .order_by(
                    case((MaterialDistillation.extractor_version == "v2", 0), else_=1).asc(),
                    case((MaterialDistillation.status == "human_confirmed", 0), else_=1).asc(),
                    MaterialDistillation.updated_at.desc(),
                    MaterialDistillation.id.desc(),
                )
            )
        ).scalars().all()
    )
    active_by_scope_key: dict[str, MaterialDistillation] = {}
    for row in rows:
        key = str(row.scope_key or f"{row.scope}:{row.chapter_id or 0}")
        if key not in active_by_scope_key:
            active_by_scope_key[key] = row

    scope_rank = {"document": 0, "chapter": 1, "book": 2}
    ordered_rows = sorted(
        active_by_scope_key.values(),
        key=lambda r: (scope_rank.get(str(r.scope), 9), int(r.chapter_id or 0), int(r.id or 0)),
    )

    total_concepts = 0
    total_edges = 0
    total_skipped = 0
    for row in ordered_rows:
        res = await sync_distillation_to_concept_graph(db, uid, row)
        total_concepts += int(res["concepts_synced"])
        total_edges += int(res["edges_added"])
        total_skipped += int(res["skipped_rejected"])

    return {
        "concepts_synced": total_concepts,
        "edges_added": total_edges,
        "skipped_rejected": total_skipped,
        "distillations_processed": len(ordered_rows),
    }


def _parse_mermaid_mindmap_to_tree(mindmap_source: str, *, fallback_root: str = "") -> dict[str, Any] | None:
    """Convert a saved Mermaid ``mindmap`` string into a nested tree dict for zero-LLM harvesting."""
    from app.services.chapter_mindmap_service import (
        _STANDALONE_CLASS_RE,
        _strip_node_shape,
        prune_non_knowledge_mindmap_source,
    )

    pruned = prune_non_knowledge_mindmap_source(mindmap_source, fallback_root=fallback_root or "知识导图")
    lines = [line for line in pruned.splitlines() if line.strip()]
    if len(lines) <= 2:
        return None

    root_line = lines[1]
    root_indent = len(root_line) - len(root_line.lstrip(" "))
    root_label = _strip_node_shape(root_line)
    if not root_label:
        return None
    root_node: dict[str, Any] = {"id": "m0", "label": root_label, "children": []}
    stack: list[tuple[int, dict[str, Any]]] = [(root_indent, root_node)]
    counter = 1

    for line in lines[2:]:
        stripped = line.strip()
        if (
            not stripped
            or stripped.lower().startswith("::icon(")
            or stripped.startswith("%%")
            or _STANDALONE_CLASS_RE.match(stripped)
        ):
            continue
        label = _strip_node_shape(stripped)
        if not label:
            continue
        indent = len(line) - len(line.lstrip(" "))
        while len(stack) > 1 and stack[-1][0] >= indent:
            stack.pop()
        node: dict[str, Any] = {"id": f"m{counter}", "label": label, "children": []}
        counter += 1
        stack[-1][1]["children"].append(node)
        stack.append((indent, node))

    return root_node if root_node["children"] else None


def _extract_candidates(content: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[tuple[str, str, str]]]:
    raw_text = str(content or "")[:80_000]
    text = _FENCED_CODE_BLOCK_RE.sub("\n", raw_text)
    text = _MD_IMAGE_RE.sub("", text)
    text = _BLOCK_MATH_RE.sub(" ", text)
    text = _CJK_INLINE_MATH_RE.sub("", text)
    text = _INLINE_MATH_RE.sub(" ", text)
    candidates: dict[str, tuple[str, str]] = {}
    aliases: list[tuple[str, str]] = []
    relations: list[tuple[str, str, str]] = []

    def add(name: str, excerpt: str, *, from_alias: bool = False, alias_inner: str = "") -> bool:
        clean = re.sub(r"\s+", " ", str(name or "")).strip(" -–—:：#")[:MAX_NAME_LENGTH]
        if not is_valid_concept_candidate(clean, from_alias=from_alias, alias_inner=alias_inner):
            return False
        normalized = normalize_concept_name(clean)
        if len(normalized) >= 2 and len(candidates) < MAX_MATERIAL_CONCEPTS:
            candidates.setdefault(normalized, (clean, str(excerpt).strip()[:280]))
            return True
        return False

    for match in _HEADING.finditer(text):
        add(match.group("name"), match.group(0))
    for match in _KNOWLEDGE_POINT_HEADING.finditer(text):
        add(match.group("name"), match.group(0))
    for match in _DEFINITION.finditer(text):
        name = match.group("name").strip()
        sep = match.group("sep")
        body = match.group("body").strip()
        if _SNAKE_CASE_KEY_RE.fullmatch(name):
            continue
        if sep == ":" and _LOWER_YAML_KEY_RE.fullmatch(name):
            continue
        if sep == ":" and name.isascii() and body.startswith(("{", "[", '"', "'")):
            continue
        add(name, match.group(0))
    for match in _INLINE.finditer(text):
        add(match.group("name"), match.group(0))
    for match in _ALIAS.finditer(text):
        name = match.group("name").strip()
        alias = match.group("alias").strip()
        if "：" in name or ":" in name or not (2 <= len(alias) <= 32):
            continue
        if any(p in alias for p in ("，", ",", "。", "；", ";", "？", "?", "！", "!", "：", ":")):
            continue
        if _CODE_ALIAS_FRAGMENT_RE.search(alias) or _SNAKE_CASE_KEY_RE.fullmatch(alias):
            continue
        alias_lower = alias.lower()
        if alias_lower in _CODE_KEYWORD_NOISE or alias_lower in _FILE_FORMAT_NOISE or alias_lower in _LATEX_COMMAND_NOISE:
            continue
        if _DECLARATIVE_PROSE_NOISE_RE.search(alias) or _VERB_OBJECT_TASK_NOISE_RE.search(alias):
            continue
        if add(name, match.group(0), from_alias=True, alias_inner=alias):
            aliases.append((name, alias))
    for pattern in (_ARROW, _PREREQUISITE):
        for match in pattern.finditer(text):
            first, second = match.group("first").strip(), match.group("second").strip()
            ok1 = add(first, match.group(0))
            ok2 = add(second, match.group(0))
            if ok1 and ok2:
                relations.append((first, second, match.group(0)))
    return list(candidates.values()), aliases, relations


async def batch_review_concepts(
    db: AsyncSession,
    user_id: int,
    *,
    action: str,
    concept_ids: list[int] | None = None,
    scope: str = "selected",
    material_id: int | None = None,
) -> dict[str, Any]:
    """Batch confirm, reject ('不是知识点'), or delete owned concepts in one transaction."""
    if action not in ("reject", "confirm", "delete"):
        raise ValueError("不支持的批量操作类型")
    uid = int(user_id)
    stmt = select(Concept).where(Concept.user_id == uid)
    if scope == "all_pending":
        stmt = stmt.where(Concept.review_status == "pending")
        if material_id is not None:
            linked_ids = select(ConceptSourceEvidence.concept_id).where(
                ConceptSourceEvidence.user_id == uid,
                ConceptSourceEvidence.source_type == "material",
                ConceptSourceEvidence.source_id == int(material_id),
            )
            stmt = stmt.where(Concept.id.in_(linked_ids))
    else:
        ids = sorted({int(cid) for cid in (concept_ids or []) if int(cid) > 0})
        if not ids:
            return {"action": action, "affected_count": 0, "concept_ids": []}
        stmt = stmt.where(Concept.id.in_(ids))

    rows = list((await db.scalars(stmt)).all())
    if not rows:
        return {"action": action, "affected_count": 0, "concept_ids": []}

    target_ids = [int(r.id) for r in rows]
    if action == "delete":
        for cid in target_ids:
            await delete_concept(db, uid, cid)
        return {"action": action, "affected_count": len(target_ids), "concept_ids": target_ids}

    next_status = "rejected" if action == "reject" else "confirmed"
    for row in rows:
        row.review_status = next_status
        await _audit(
            db, uid, int(row.id), "batch_review",
            payload={"review_status": next_status, "scope": scope},
        )
        await _enqueue_concept_projection(db, user_id=uid, concept_id=int(row.id))
    await db.commit()
    return {"action": action, "review_status": next_status, "affected_count": len(target_ids), "concept_ids": target_ids}


async def forget_material_concepts(
    db: AsyncSession,
    user_id: int,
    material_id: int,
    *,
    remove_chapter_links: bool = False,
) -> dict[str, int]:
    """Remove only the derived source facts owned by the deleted/updated material."""
    evidence = list((
        await db.execute(
            select(ConceptSourceEvidence).where(
                ConceptSourceEvidence.user_id == int(user_id),
                ConceptSourceEvidence.source_type == "material",
                ConceptSourceEvidence.source_id == int(material_id),
            )
        )
    ).scalars().all())
    concept_ids = {int(row.concept_id) for row in evidence}
    edge_ids = {int(row.edge_id) for row in evidence if row.edge_id is not None}
    for row in evidence:
        await db.delete(row)
    await db.execute(
        delete(ConceptLink).where(
            ConceptLink.user_id == int(user_id),
            ConceptLink.target_type == "material",
            ConceptLink.target_id == int(material_id),
        )
    )
    if remove_chapter_links:
        chapter_ids = list((
            await db.execute(
                select(Chapter.id)
                .join(Material, Material.id == Chapter.material_id)
                .where(Chapter.material_id == int(material_id), Material.user_id == int(user_id))
            )
        ).scalars().all())
        if chapter_ids:
            await db.execute(
                delete(ConceptLink).where(
                    ConceptLink.user_id == int(user_id), ConceptLink.target_type == "chapter",
                    ConceptLink.target_id.in_(chapter_ids),
                )
            )
    await db.flush()
    removed_edges = 0
    for edge_id in sorted(edge_ids):
        edge = await db.scalar(
            select(ConceptEdge).where(ConceptEdge.id == edge_id, ConceptEdge.user_id == int(user_id))
        )
        if edge is None or edge.source != "material_extract":
            continue
        remaining = await db.scalar(
            select(ConceptSourceEvidence.id).where(ConceptSourceEvidence.edge_id == edge_id).limit(1)
        )
        if remaining is None:
            await db.delete(edge)
            removed_edges += 1

    removed_concepts = 0
    for concept_id in sorted(concept_ids):
        concept = await db.scalar(
            select(Concept).where(Concept.id == concept_id, Concept.user_id == int(user_id))
        )
        if concept is None or concept.source not in ("material_extract", "chapter_outline") or concept.review_status != "pending":
            continue
        has_source = await db.scalar(
            select(ConceptSourceEvidence.id).where(ConceptSourceEvidence.concept_id == concept_id).limit(1)
        )
        has_links = await db.scalar(select(ConceptLink.id).where(ConceptLink.concept_id == concept_id).limit(1))
        has_learning = await db.scalar(
            select(LearnerEvidence.id).where(LearnerEvidence.concept_id == concept_id).limit(1)
        )
        has_wrong_question = await db.scalar(
            select(WrongQuestion.id).where(WrongQuestion.concept_id == concept_id).limit(1)
        )
        if has_source is None and has_links is None and has_learning is None and has_wrong_question is None:
            state = await db.scalar(
                select(UserConceptState).where(
                    UserConceptState.user_id == int(user_id), UserConceptState.concept_id == concept_id,
                )
            )
            if state is not None:
                await db.delete(state)
                await db.flush()
            await db.delete(concept)
            removed_concepts += 1
    await db.flush()
    return {"removed_evidence": len(evidence), "removed_edges": removed_edges, "removed_concepts": removed_concepts}


async def sync_material_concepts(db: AsyncSession, user_id: int, material: Material) -> dict[str, Any]:
    """Extract bounded local candidates without any model call or network access.

    Tier 1: Prefer verified Distillation v2 rows when available (zero regex scraping).
    Tier 2: For chaptered undistilled materials, harvest saved mindmaps + clean chapter outlines only.
    Fallback: For short unchaptered documents, run hardened regex extraction (code blocks stripped).
    """
    if int(material.user_id) != int(user_id):
        raise LookupError("资料不存在")
    if settings.KNOWLEDGE_V2_ENABLED:
        from app.services.knowledge_extraction_service import get_material_extraction_summary
        from app.services.knowledge_source_service import register_material_source

        await register_material_source(
            db,
            user_id=int(user_id),
            material_id=int(material.id),
        )
        summary = await get_material_extraction_summary(
            db,
            user_id=int(user_id),
            material_id=int(material.id),
        )
        return {
            "material_id": int(material.id),
            "status": summary["status"],
            "pending_claim_count": summary["pending_claim_count"],
            "extraction": summary,
        }

    uid = int(user_id)
    mid = int(material.id)
    version = await _source_version(db, uid, mid)

    # Tier 1: If active verified distillations exist, sync directly from distillation (skip regex completely!)
    has_distillation = await db.scalar(
        select(MaterialDistillation.id).where(
            MaterialDistillation.user_id == uid,
            MaterialDistillation.material_id == mid,
            MaterialDistillation.status.in_(("auto_verified", "human_confirmed")),
            MaterialDistillation.scope.in_(("chapter", "document", "book")),
        ).limit(1)
    )
    if has_distillation is not None:
        synced = await backfill_distilled_concepts_for_material(db, uid, mid)
        return {
            "material_id": mid,
            "source_version": version,
            "created_concepts": int(synced["concepts_synced"]),
            "pending_concepts": 0,
            "created_aliases": 0,
            "created_edges": int(synced["edges_added"]),
            "skipped_rejected": int(synced["skipped_rejected"]),
            "source": "distillation",
            "status": "distillation_synced" if synced["concepts_synced"] > 0 else "empty",
        }

    source_rows = list((
        await db.execute(
            select(ConceptSourceEvidence).where(
                ConceptSourceEvidence.user_id == uid,
                ConceptSourceEvidence.source_type == "material",
                ConceptSourceEvidence.source_id == mid,
            )
        )
    ).scalars().all())
    if source_rows and all(int(row.source_version) == version for row in source_rows):
        return {
            "material_id": mid,
            "source_version": version,
            "created_concepts": 0,
            "pending_concepts": 0,
            "status": "unchanged",
        }
    if source_rows:
        await forget_material_concepts(db, uid, mid)

    # Tier 2: Chaptered material without distillations yet — harvest saved mindmaps + clean chapter outline only
    chapters = list(
        (
            await db.execute(
                select(Chapter)
                .where(Chapter.material_id == mid)
                .order_by(Chapter.order_index.asc(), Chapter.id.asc())
            )
        ).scalars().all()
    )
    if chapters:
        from app.services.chapter_mindmap_service import is_non_knowledge_mindmap_label
        from app.services.mindmap_graph_service import harvest_mindmap_to_concept_graph

        mindmap_concepts = 0
        mindmap_edges = 0
        for ch in chapters:
            raw_mm = str(ch.mindmap_source or "").strip()
            if not raw_mm:
                continue
            tree = _parse_mermaid_mindmap_to_tree(raw_mm, fallback_root=str(ch.title or ""))
            if tree is None:
                continue
            harvest = await harvest_mindmap_to_concept_graph(
                db,
                user_id=uid,
                root=tree,
                material_id=mid,
                chapter_id=int(ch.id),
            )
            mindmap_concepts += int(harvest.get("concepts_touched") or 0)
            mindmap_edges += int(harvest.get("edges_added") or 0)

        outline_by_name: dict[str, Concept] = {}
        for ch in chapters:
            if len(outline_by_name) >= MAX_OUTLINE_FALLBACK_CONCEPTS:
                break
            raw_title = str(ch.title or "").strip()
            if not raw_title or is_non_knowledge_mindmap_label(raw_title):
                continue
            clean_title, _ = _normalize_distilled_concept_name(raw_title)
            if not clean_title or is_non_knowledge_mindmap_label(clean_title):
                continue
            norm = normalize_concept_name(clean_title)
            if norm in outline_by_name:
                continue
            existing = await _find_existing_concept_any_status(db, uid, norm)
            if existing is not None and existing.review_status == "rejected":
                continue
            concept = await upsert_concept(
                db, uid, clean_title, source="chapter_outline", review_status="pending",
            )
            if concept is None:
                continue
            outline_by_name[norm] = concept
            await link_concept(db, uid, int(concept.id), "material", mid)
            await link_concept(db, uid, int(concept.id), "chapter", int(ch.id))
            await record_concept_source_evidence(
                db, uid, int(concept.id), source_type="material", source_id=mid,
                source_version=version, excerpt=raw_title[:280], confidence=0.72,
                review_status=("confirmed" if concept.review_status == "confirmed" else "pending"),
            )

        pending_count = sum(1 for c in outline_by_name.values() if c.review_status == "pending")
        total_created = len(outline_by_name) + mindmap_concepts
        if outline_by_name:
            await _audit(
                db, uid, int(next(iter(outline_by_name.values())).id), "material_extracted", actor="system",
                payload={
                    "material_id": mid,
                    "source_version": version,
                    "concept_count": len(outline_by_name),
                    "source": "chapter_outline",
                },
            )
        return {
            "material_id": mid,
            "source_version": version,
            "created_concepts": total_created,
            "pending_concepts": pending_count,
            "created_aliases": 0,
            "created_edges": mindmap_edges,
            "source": "chapter_outline",
            "status": "pending_review" if pending_count > 0 else ("confirmed" if total_created > 0 else "empty"),
        }

    candidates, aliases, relations = await asyncio.to_thread(_extract_candidates, str(material.content or ""))
    by_name: dict[str, Concept] = {}
    for name, excerpt in candidates:
        norm = normalize_concept_name(name)
        existing = await _find_existing_concept_any_status(db, uid, norm)
        if existing is not None and existing.review_status == "rejected":
            continue
        concept = await upsert_concept(
            db, uid, name, source="material_extract", review_status="pending",
        )
        if concept is None:
            continue
        by_name[norm] = concept
        await link_concept(db, uid, int(concept.id), "material", mid)
        await record_concept_source_evidence(
            db, uid, int(concept.id), source_type="material", source_id=mid,
            source_version=version, excerpt=excerpt or name, confidence=0.78,
            review_status=("confirmed" if concept.review_status == "confirmed" else "pending"),
        )

    created_aliases = 0
    for name, alias in aliases:
        concept = by_name.get(normalize_concept_name(name))
        if concept is None:
            continue
        try:
            result = await add_concept_alias(
                db, uid, int(concept.id), alias, source="material_extract", audit=False,
            )
            created_aliases += int(bool(result.get("created")))
        except ValueError:
            continue

    created_edges = 0
    for first, second, excerpt in relations:
        start, end = by_name.get(normalize_concept_name(first)), by_name.get(normalize_concept_name(second))
        if start is None or end is None:
            continue
        if await add_edge(
            db, uid, int(start.id), int(end.id), "prerequisite_of", confidence=0.72,
            source="material_extract", review_status="pending",
        ):
            created_edges += 1
        edge = await db.scalar(
            select(ConceptEdge).where(
                ConceptEdge.user_id == uid, ConceptEdge.from_concept_id == int(start.id),
                ConceptEdge.to_concept_id == int(end.id), ConceptEdge.edge_type == "prerequisite_of",
            )
        )
        if edge is not None:
            await record_concept_source_evidence(
                db, uid, int(end.id), source_type="material", source_id=mid,
                edge_id=int(edge.id), source_version=version, excerpt=excerpt, confidence=0.72,
                review_status=("confirmed" if edge.review_status == "confirmed" else "pending"),
            )
    if by_name:
        await _audit(
            db, uid, int(next(iter(by_name.values())).id), "material_extracted", actor="system",
            payload={"material_id": mid, "source_version": version, "concept_count": len(by_name)},
        )
    pending_count = sum(1 for c in by_name.values() if c.review_status == "pending")
    return {
        "material_id": mid, "source_version": version, "created_concepts": len(by_name),
        "pending_concepts": pending_count,
        "created_aliases": created_aliases, "created_edges": created_edges,
        "status": "pending_review" if by_name else "empty",
    }


async def get_prerequisite_gaps(
    db: AsyncSession,
    user_id: int,
    concept_id: int,
    *,
    max_depth: int = 3,
    mastery_threshold: float = 70.0,
) -> list[dict[str, Any]]:
    await _owned_concept(db, user_id, concept_id)
    frontier = {int(concept_id)}
    visited = set(frontier)
    gaps: list[dict[str, Any]] = []
    for depth in range(1, max(1, min(5, int(max_depth))) + 1):
        if not frontier:
            break
        rows = (
            await db.execute(
                select(ConceptEdge, Concept, UserConceptState)
                .join(Concept, Concept.id == ConceptEdge.from_concept_id)
                .outerjoin(
                    UserConceptState,
                    (UserConceptState.user_id == int(user_id))
                    & (UserConceptState.concept_id == ConceptEdge.from_concept_id),
                )
                .where(
                    ConceptEdge.user_id == int(user_id), ConceptEdge.edge_type == "prerequisite_of",
                    ConceptEdge.review_status == "confirmed", ConceptEdge.to_concept_id.in_(frontier),
                    Concept.user_id == int(user_id), Concept.review_status == "confirmed",
                )
            )
        ).all()
        next_frontier: set[int] = set()
        for edge, concept, state in rows:
            if int(concept.id) in visited:
                continue
            visited.add(int(concept.id))
            next_frontier.add(int(concept.id))
            mastery = float(state.mastery_estimate) if state is not None else 0.0
            confidence = float(state.confidence) if state is not None else 0.0
            if mastery < float(mastery_threshold) or confidence < 0.45:
                gaps.append({
                    "concept_id": int(concept.id), "name": concept.name,
                    "mastery_estimate": round(mastery, 2), "confidence": round(confidence, 4),
                    "forgetting_risk": round(float(state.forgetting_risk), 4) if state is not None else 0.85,
                    "depth": depth, "blocks_concept_id": int(edge.to_concept_id),
                    "reason": f"先修概念“{concept.name}”掌握度 {mastery:.0f}%，尚不足以支撑当前学习。",
                })
        frontier = next_frontier
    return sorted(gaps, key=lambda item: (item["depth"], item["mastery_estimate"], item["concept_id"]))


async def get_concept_detail(db: AsyncSession, user_id: int, concept_id: int) -> dict[str, Any]:
    concept = await _owned_concept(db, user_id, concept_id)
    aliases = (
        await db.execute(
            select(ConceptAlias).where(
                ConceptAlias.user_id == int(user_id), ConceptAlias.concept_id == int(concept.id),
            ).order_by(ConceptAlias.id.asc())
        )
    ).scalars().all()
    source_evidence = (
        await db.execute(
            select(ConceptSourceEvidence).where(
                ConceptSourceEvidence.user_id == int(user_id), ConceptSourceEvidence.concept_id == int(concept.id),
            ).order_by(ConceptSourceEvidence.created_at.desc(), ConceptSourceEvidence.id.desc()).limit(100)
        )
    ).scalars().all()
    neighborhood = await get_concept_neighborhood(db, user_id, int(concept.id), depth=1)
    return {
        "id": int(concept.id), "name": concept.name, "description": concept.description,
        "source": concept.source, "review_status": concept.review_status,
        "aliases": [{"id": int(row.id), "alias": row.alias, "source": row.source} for row in aliases],
        "source_evidence": [
            {
                "id": int(row.id), "edge_id": row.edge_id, "source_type": row.source_type,
                "source_id": int(row.source_id), "source_version": int(row.source_version),
                "excerpt": row.excerpt, "confidence": float(row.confidence),
                "review_status": row.review_status,
                "created_at": to_utc_iso(row.created_at) if row.created_at else None,
            }
            for row in source_evidence
        ],
        "neighborhood": neighborhood,
        "prerequisite_gaps": await get_prerequisite_gaps(db, user_id, int(concept.id)),
    }


async def review_concept(
    db: AsyncSession,
    user_id: int,
    concept_id: int,
    review_status: str,
) -> dict[str, Any]:
    if review_status not in {"confirmed", "rejected"}:
        raise ValueError("review_status 必须为 confirmed 或 rejected")
    concept = await _owned_concept(db, user_id, concept_id)
    previous = concept.review_status
    concept.review_status = review_status
    rows = (
        await db.execute(
            select(ConceptSourceEvidence).where(
                ConceptSourceEvidence.user_id == int(user_id), ConceptSourceEvidence.concept_id == int(concept.id),
            )
        )
    ).scalars().all()
    for row in rows:
        if row.edge_id is None:
            row.review_status = review_status

    incident = (
        await db.execute(
            select(ConceptEdge).where(
                ConceptEdge.user_id == int(user_id),
                or_(ConceptEdge.from_concept_id == int(concept.id), ConceptEdge.to_concept_id == int(concept.id)),
            )
        )
    ).scalars().all()
    for edge in incident:
        if review_status == "rejected":
            edge.review_status = "rejected"
        else:
            endpoints = (
                await db.execute(
                    select(Concept.review_status).where(
                        Concept.user_id == int(user_id),
                        Concept.id.in_([int(edge.from_concept_id), int(edge.to_concept_id)]),
                    )
                )
            ).scalars().all()
            if len(endpoints) == 2 and all(status == "confirmed" for status in endpoints):
                edge.review_status = "confirmed"
        edge_evidence = (
            await db.execute(select(ConceptSourceEvidence).where(ConceptSourceEvidence.edge_id == int(edge.id)))
        ).scalars().all()
        for evidence in edge_evidence:
            evidence.review_status = edge.review_status
    await _audit(
        db, user_id, int(concept.id), "reviewed",
        payload={"previous_status": previous, "review_status": review_status},
    )
    await _enqueue_concept_projection(
        db,
        user_id=int(user_id),
        concept_id=int(concept.id),
    )
    return await get_concept_detail(db, user_id, int(concept.id))


async def create_concept_relation(
    db: AsyncSession,
    user_id: int,
    from_concept_id: int,
    to_concept_id: int,
    edge_type: str,
    *,
    confidence: float = 1.0,
) -> dict[str, Any]:
    await _owned_concept(db, user_id, from_concept_id)
    await _owned_concept(db, user_id, to_concept_id)
    canonical_type = "prerequisite_of" if edge_type == "prerequisite" else edge_type

    def same_edge():
        return select(ConceptEdge).where(
            ConceptEdge.user_id == int(user_id), ConceptEdge.edge_type == canonical_type,
            edge_pair_clause(int(from_concept_id), int(to_concept_id), canonical_type),
        ).order_by(ConceptEdge.id.asc()).limit(1)

    # A relation the user once rejected is restored in place (keeping its
    # provenance) rather than reported as a duplicate.
    restored = False
    edge = await db.scalar(same_edge().where(ConceptEdge.review_status == "rejected"))
    if edge is not None:
        if canonical_type == "prerequisite_of" and await creates_prerequisite_cycle(
            db, user_id, int(from_concept_id), int(to_concept_id)
        ):
            raise ValueError("关系已存在、类型无效，或者会造成先修循环")
        edge.review_status = "confirmed"
        edge.source = "manual"
        edge.confidence = max(0.0, min(1.0, float(confidence)))
        for row in (
            await db.execute(select(ConceptSourceEvidence).where(ConceptSourceEvidence.edge_id == int(edge.id)))
        ).scalars().all():
            row.review_status = "confirmed"
        await db.flush()
        restored = True
    else:
        created = await add_edge(
            db, user_id, from_concept_id, to_concept_id, edge_type,
            confidence=confidence, source="manual", review_status="confirmed",
        )
        if not created:
            raise ValueError("关系已存在、类型无效，或者会造成先修循环")
        edge = await db.scalar(same_edge())
    await _audit(
        db, user_id, int(to_concept_id), "relation_added",
        payload={
            "edge_id": int(edge.id), "from_concept_id": int(from_concept_id), "edge_type": canonical_type,
            "restored": restored,
        },
    )
    return {
        "id": int(edge.id), "from_concept_id": int(edge.from_concept_id), "to_concept_id": int(edge.to_concept_id),
        "edge_type": canonical_type, "confidence": float(edge.confidence), "review_status": edge.review_status,
        "restored": restored,
    }


async def review_concept_relation(
    db: AsyncSession,
    user_id: int,
    edge_id: int,
    review_status: str,
) -> dict[str, Any]:
    if review_status not in {"confirmed", "rejected"}:
        raise ValueError("review_status 必须为 confirmed 或 rejected")
    edge = await db.scalar(select(ConceptEdge).where(ConceptEdge.id == int(edge_id), ConceptEdge.user_id == int(user_id)))
    if edge is None:
        raise LookupError("概念关系不存在")
    if review_status == "confirmed":
        pending = await db.scalar(
            select(Concept.id).where(
                Concept.user_id == int(user_id),
                Concept.id.in_([int(edge.from_concept_id), int(edge.to_concept_id)]),
                Concept.review_status != "confirmed",
            )
        )
        if pending is not None:
            raise ValueError("确认关系前需要先确认两端概念")
    edge.review_status = review_status
    source_rows = (
        await db.execute(select(ConceptSourceEvidence).where(ConceptSourceEvidence.edge_id == int(edge.id)))
    ).scalars().all()
    for row in source_rows:
        row.review_status = review_status
    await _audit(
        db, user_id, int(edge.to_concept_id), "relation_reviewed",
        payload={"edge_id": int(edge.id), "review_status": review_status},
    )
    return {"id": int(edge.id), "review_status": edge.review_status}


async def merge_concepts(
    db: AsyncSession,
    user_id: int,
    target_concept_id: int,
    source_concept_id: int,
) -> dict[str, Any]:
    target = await _owned_concept(db, user_id, target_concept_id)
    source = await _owned_concept(db, user_id, source_concept_id)
    if int(target.id) == int(source.id):
        raise ValueError("不能将概念与自身合并")
    source_name = source.name
    target_id, source_id = int(target.id), int(source.id)
    migrated = {
        "aliases": 0,
        "links": 0,
        "edges": 0,
        "source_evidence": 0,
        "learner_evidence": 0,
        "wrong_questions": 0,
        "claim_links": 0,
        "resolution_candidates": 0,
    }

    aliases = list((
        await db.execute(select(ConceptAlias).where(ConceptAlias.user_id == int(user_id), ConceptAlias.concept_id == source_id))
    ).scalars().all())
    for row in aliases:
        if row.alias_normalized == target.name_normalized:
            await db.delete(row)
        else:
            row.concept_id = target_id
            migrated["aliases"] += 1
    await db.flush()

    links = list((
        await db.execute(select(ConceptLink).where(ConceptLink.user_id == int(user_id), ConceptLink.concept_id == source_id))
    ).scalars().all())
    for row in links:
        duplicate = await db.scalar(
            select(ConceptLink.id).where(
                ConceptLink.user_id == int(user_id), ConceptLink.concept_id == target_id,
                ConceptLink.target_type == row.target_type, ConceptLink.target_id == row.target_id,
            )
        )
        if duplicate is not None:
            await db.delete(row)
        else:
            row.concept_id = target_id
            migrated["links"] += 1
        await db.flush()

    edges = list((
        await db.execute(
            select(ConceptEdge).where(
                ConceptEdge.user_id == int(user_id),
                or_(ConceptEdge.from_concept_id == source_id, ConceptEdge.to_concept_id == source_id),
            )
        )
    ).scalars().all())
    for edge in edges:
        start = target_id if int(edge.from_concept_id) == source_id else int(edge.from_concept_id)
        end = target_id if int(edge.to_concept_id) == source_id else int(edge.to_concept_id)
        if start == end:
            await db.delete(edge)
            await db.flush()
            continue
        duplicate = await db.scalar(
            select(ConceptEdge).where(
                ConceptEdge.user_id == int(user_id), ConceptEdge.id != int(edge.id),
                ConceptEdge.from_concept_id == start, ConceptEdge.to_concept_id == end,
                ConceptEdge.edge_type == edge.edge_type,
            )
        )
        if duplicate is not None:
            supporting_rows = (
                await db.execute(select(ConceptSourceEvidence).where(ConceptSourceEvidence.edge_id == int(edge.id)))
            ).scalars().all()
            for supporting in supporting_rows:
                supporting.edge_id = int(duplicate.id)
            await db.delete(edge)
        else:
            edge.from_concept_id, edge.to_concept_id = start, end
            migrated["edges"] += 1
        await db.flush()

    provenance = (
        await db.execute(
            select(ConceptSourceEvidence).where(
                ConceptSourceEvidence.user_id == int(user_id), ConceptSourceEvidence.concept_id == source_id,
            )
        )
    ).scalars().all()
    for row in provenance:
        row.concept_id = target_id
        migrated["source_evidence"] += 1

    evidence_rows = list((
        await db.execute(
            select(LearnerEvidence).where(LearnerEvidence.user_id == int(user_id), LearnerEvidence.concept_id == source_id)
        )
    ).scalars().all())
    for row in evidence_rows:
        duplicate = None
        if row.source_event_id is not None:
            duplicate = await db.scalar(
                select(LearnerEvidence.id).where(
                    LearnerEvidence.user_id == int(user_id), LearnerEvidence.concept_id == target_id,
                    LearnerEvidence.evidence_type == row.evidence_type,
                    LearnerEvidence.source_event_id == row.source_event_id,
                )
            )
        if duplicate is None:
            row.concept_id = target_id
            migrated["learner_evidence"] += 1
        else:
            await db.delete(row)
        await db.flush()

    wrong_rows = (
        await db.execute(select(WrongQuestion).where(WrongQuestion.user_id == int(user_id), WrongQuestion.concept_id == source_id))
    ).scalars().all()
    for row in wrong_rows:
        row.concept_id = target_id
        migrated["wrong_questions"] += 1
    claim_links = list(
        (
            await db.scalars(
                select(ClaimConceptLink).where(
                    ClaimConceptLink.user_id == int(user_id),
                    ClaimConceptLink.concept_id == source_id,
                )
            )
        ).all()
    )
    for row in claim_links:
        duplicate = await db.scalar(
            select(ClaimConceptLink).where(
                ClaimConceptLink.user_id == int(user_id),
                ClaimConceptLink.claim_id == int(row.claim_id),
                ClaimConceptLink.concept_id == target_id,
                ClaimConceptLink.relation_type == row.relation_type,
            )
        )
        if duplicate is not None:
            duplicate.confidence = max(float(duplicate.confidence), float(row.confidence))
            if duplicate.review_status != "confirmed" and row.review_status == "confirmed":
                duplicate.review_status = "confirmed"
            await db.delete(row)
        else:
            row.concept_id = target_id
            migrated["claim_links"] += 1
        await db.flush()
    candidates = list(
        (
            await db.scalars(
                select(EntityResolutionCandidate).where(
                    EntityResolutionCandidate.user_id == int(user_id),
                    or_(
                        EntityResolutionCandidate.candidate_concept_id == source_id,
                        EntityResolutionCandidate.resolved_concept_id == source_id,
                    ),
                )
            )
        ).all()
    )
    for row in candidates:
        if row.candidate_concept_id == source_id:
            row.candidate_concept_id = target_id
        if row.resolved_concept_id == source_id:
            row.resolved_concept_id = target_id
        migrated["resolution_candidates"] += 1
    outbox_rows = (
        await db.execute(
            select(ProjectionOutbox).where(ProjectionOutbox.user_id == int(user_id), ProjectionOutbox.concept_id == source_id)
        )
    ).scalars().all()
    for row in outbox_rows:
        row.concept_id = target_id
    source_audits = (
        await db.execute(
            select(ConceptAuditEvent).where(
                ConceptAuditEvent.user_id == int(user_id), ConceptAuditEvent.concept_id == source_id,
            )
        )
    ).scalars().all()
    for row in source_audits:
        row.concept_id = target_id
    source_state = await db.scalar(
        select(UserConceptState).where(UserConceptState.user_id == int(user_id), UserConceptState.concept_id == source_id)
    )
    if source_state is not None:
        await db.delete(source_state)
        await db.flush()
    await db.delete(source)
    await db.flush()
    await add_concept_alias(db, user_id, target_id, source_name, source="merge", audit=False)
    await recompute_concept_state(db, user_id, target_id)
    await _audit(
        db, user_id, target_id, "merged",
        payload={"source_concept_id": source_id, "source_name": source_name, "migrated": migrated},
    )
    await _enqueue_concept_projection_delete(
        db,
        user_id=int(user_id),
        concept_id=source_id,
    )
    await _enqueue_concept_projection(
        db,
        user_id=int(user_id),
        concept_id=target_id,
    )
    detail = await get_concept_detail(db, user_id, target_id)
    detail["merge"] = {"source_concept_id": source_id, "migrated": migrated}
    return detail


async def split_concept(
    db: AsyncSession,
    user_id: int,
    concept_id: int,
    *,
    name: str,
    alias_ids: list[int] | None = None,
    source_evidence_ids: list[int] | None = None,
    link_ids: list[int] | None = None,
) -> dict[str, Any]:
    source = await _owned_concept(db, user_id, concept_id)
    existing = await db.scalar(
        select(Concept.id).where(
            Concept.user_id == int(user_id), Concept.name_normalized == normalize_concept_name(name),
        )
    )
    if existing is not None:
        raise ValueError("拆分后的概念名称已存在")
    target = await upsert_concept(db, user_id, name, source="manual", review_status="confirmed")
    if target is None:
        raise ValueError("拆分后的概念名称无效")
    moved = {"aliases": 0, "source_evidence": 0, "links": 0}
    for model, identifiers, key in (
        (ConceptAlias, alias_ids or [], "aliases"),
        (ConceptSourceEvidence, source_evidence_ids or [], "source_evidence"),
        (ConceptLink, link_ids or [], "links"),
    ):
        for row_id in set(int(value) for value in identifiers):
            row = await db.scalar(
                select(model).where(model.id == row_id, model.user_id == int(user_id), model.concept_id == int(source.id))
            )
            if row is None:
                raise ValueError(f"无法迁移不属于原概念的记录: {row_id}")
            row.concept_id = int(target.id)
            if isinstance(row, ConceptSourceEvidence) and row.edge_id is not None:
                row.edge_id = None
            moved[key] += 1
    await db.flush()
    await _audit(
        db, user_id, int(source.id), "split",
        payload={"new_concept_id": int(target.id), "new_name": target.name, "moved": moved},
    )
    await _audit(
        db, user_id, int(target.id), "split_created",
        payload={"source_concept_id": int(source.id), "moved": moved},
    )
    await _enqueue_concept_projection(
        db,
        user_id=int(user_id),
        concept_id=int(source.id),
    )
    await _enqueue_concept_projection(
        db,
        user_id=int(user_id),
        concept_id=int(target.id),
    )
    detail = await get_concept_detail(db, user_id, int(target.id))
    detail["split"] = {"source_concept_id": int(source.id), "moved": moved}
    return detail


async def delete_concept(db: AsyncSession, user_id: int, concept_id: int) -> dict[str, Any]:
    concept = await _owned_concept(db, user_id, concept_id)
    identifier, name = int(concept.id), concept.name
    wrong_rows = (
        await db.execute(
            select(WrongQuestion).where(WrongQuestion.user_id == int(user_id), WrongQuestion.concept_id == identifier)
        )
    ).scalars().all()
    for row in wrong_rows:
        row.concept_id = None
    await _audit(db, user_id, None, "deleted", payload={"concept_id": identifier, "name": name})
    await db.delete(concept)
    await db.flush()
    await _enqueue_concept_projection_delete(
        db,
        user_id=int(user_id),
        concept_id=identifier,
    )
    return {"deleted": True, "concept_id": identifier, "name": name}


async def list_concept_audit(
    db: AsyncSession, user_id: int, concept_id: int, *, limit: int = 50,
) -> list[dict[str, Any]]:
    await _owned_concept(db, user_id, concept_id)
    rows = (
        await db.execute(
            select(ConceptAuditEvent).where(
                ConceptAuditEvent.user_id == int(user_id), ConceptAuditEvent.concept_id == int(concept_id),
            ).order_by(ConceptAuditEvent.id.desc()).limit(max(1, min(200, int(limit))))
        )
    ).scalars().all()
    return [
        {
            "id": int(row.id), "operation": row.operation, "actor": row.actor,
            "payload": row.payload or {}, "created_at": to_utc_iso(row.created_at) if row.created_at else None,
        }
        for row in rows
    ]
