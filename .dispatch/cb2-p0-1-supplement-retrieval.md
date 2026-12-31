# 任务 CB2-P0-1：证据不足时自动补检索（不是"每次多检索一轮"）

## 现状（已核实）
- 检索在两条链路：① `app/agents/chat_agent.py:75` `_router_search` + `app/agents/agent_kernel.py:165` `context_retrieve` 作为**工具**给模型，模型自己决定调不调；② `app/services/material_service.py:669` `_retrieve_material_context` 单次 `backend.search` 后直接 `"".join` 进 prompt，**失败/为空就退到 `material.content[:4000]` 兜底**。
- 没有任何"检索结果够不够"的判定，也没有"用改写后的 query 再检索一次"的逻辑（全仓 grep `rewrite_query|sub_query|decompose|multi_query|expand_query` 命中 7 处全是 SQLAlchemy `.subquery()`）。
- 结果：复合问题（"第 3 章和第 5 章的工艺差异，各自对良率的影响"）只拿一次 top_k=5，覆盖不到两个主题，模型就只能编或只答一半。

## 契约（只做"证据不足 → 一次补充检索"）
1. **判定函数**（可测、无 LLM）：`needs_more_evidence(query, hits) -> list[str]` 返回缺失的子主题关键词列表：
   - 把 query 按 中文标点/「和/与/以及/、」切成子串，抽 2 字以上实词片段（简单过滤停用词即可，别上分词新依赖，`jieba` 已装可用）；
   - 命中覆盖率 = 每个子片段在 `hit.text` 里出现（大小写/空白归一）的比例，< 0.9 视为未覆盖；
   - 同时 hits 为空、或 `max(score) < RAG_SIMILARITY_THRESHOLD`（`config.py` 已有）都算不足。
2. **补检索**：仅在「不足」时，用未覆盖子片段拼成新 query（`" ".join(missing)`），再检索 1 次（`top_k` 取原值一半向上取整，最少 3），把新命中**追加**到原 hits（按 excerpt 去重，别再重复）。
3. **上限**：整条回答链路最多 **2 次**检索（1 主 + 1 补），不许循环；补检索耗时超过 800ms 就放弃并用原 hits；失败必须静默降级到原行为。
4. **可观测**：补检索触发时 `logger.info("rag_supplement_triggered", extra=...)`，记录 missing 片段数、原/新命中数。
5. **开关**：env `RAG_SUPPLEMENT_ENABLED`（默认 `true`）；false 时行为与现在完全一致。

## 落点
- 新增 `backend/app/services/rag_supplement.py`（判定 + 补检索纯函数/服务）；
- 接入点：`material_service.py:_retrieve_material_context` 必接；chat agent 的 `context_retrieve` 工具里也接（先判再补，返回里加 `supplemented: true/false`）。**先在交付里写明你确认的主链路调用位置（贴 grep 输出）**。

## 禁止
- 禁止 `git commit/push/reset/checkout`，禁止 `docker`，禁止重启容器。
- 禁止用 LLM 做查询改写（本任务零额外模型调用，纯规则）；LLM 改写另开任务。
- 禁止改召回分数、rerank 配置、去重逻辑（并行任务在改 `retrieval_router.py` 融合段，你不要动那个函数）。
- 禁止把 max 次数放宽到 3 次以上。

## 验收（必须贴真实输出）
1. 单测 `tests/test_rag_supplement.py`：单主题 query 不触发；双主题 query 触发且 missing 正确；hits 为空触发；开关 false 不触发；重复 excerpt 被去重。全绿。
2. 真实数据（**只读例外**：允许 `docker exec maieutor-db-1 psql -U postgres -d study_assistant -tAc "SELECT ..."`，允许 `docker exec maieutor-backend-1 python - <<'PY' ... PY` 跑只读脚本；禁止其它 docker 命令、禁止写库、禁止重启容器）：
   - 单主题 query（如 `再流焊 温度曲线`）→ `supplemented=False`，检索次数 1；
   - 双主题 query（如 `再流焊 和 波峰焊 的工艺差异`）→ `supplemented=True`，打印两轮 query 与各自命中 `source_id/page`，最终上下文覆盖两个主题（在文本里两种工艺词都出现）。
3. 延迟：打印单/双主题各自检索耗时，双主题不得超 2 倍。

## 交付
回复里给：改动文件 + 关键 diff + 判定函数真实输出 + 单双主题对比。不要写计划，不要问问题，做完再回。
