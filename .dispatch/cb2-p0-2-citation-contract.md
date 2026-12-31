# 任务 CB2-P0-2：建立页码引用契约（hits 带页码 → prompt 只许引用给定页 → 校验 → 前端可点）

## 现状（已实测，别重复调研）
- `backend/app/services/retrieval_router.py` 的 `RetrievalHit` 只有 `source_id / source_type / score / excerpt / metadata`，**没有 page 字段**；页码只以文本 `[第 254 页]` 混在 excerpt 里（实测命中 excerpt 开头就是 `… | [第 254 页] | 242 SMT 核心工艺解析与…`）。
- prompt 没规定引用格式；全库 `chat_messages` 仅 1 条 assistant 含 `[P.`。
- `frontend/src/ui/controls.tsx:204` 有 `/* ---------- Citation ---------- */` 与 `Cite` 组件，**全仓零引用**（没接进消息渲染）。

## 契约（四段，缺一不可）
1. **页码入库**：检索命中后，从 excerpt 解析 `[第 N 页]`（可能多个，取 min/max；也支持 `[第 a–b 页]` 破折号/波浪号变体），写入 `hit.metadata["page_from"/"page_to"]`。若 chunk 记录本身有 page 字段（`material_retrieval_backend.py` 的 chunk 表/集合若带 `page`），优先用结构化字段，文本解析只作兜底。解析函数单独可测：`parse_page_span(text) -> tuple[int,int] | None`。
2. **prompt 约定**：在喂给模型的学习资料片段里，每段前标注来源与页码，例如 `【资料 m9 · 第 254 页】`；system prompt 增加一句硬约束：引用资料时必须写 `[[P.页码]]`，页码只能取上面给出的页码，不许编造页码，无资料支撑的结论不许带引用。
3. **生成后校验**：回答落库前对 `[[P.n]]` 做集合校验，`n` 不在本次 contexts 页码集合内 → 降级为纯文本 `（未在资料中定位）` 并 `logger.warning` 计数；同时提供 `metrics` 计数（本任务不要求暴露新接口，日志即可）。
4. **前端可点**：把 `Cite` 接进助手消息渲染（Markdown 渲染前把 `[[P.n]]` 替换成 Cite 节点或渲染后替换为 button），点击跳 `/materials/<material_id>?page=n`；material_id 从该引用所在资料段取；无法确定 material 时只显示页码不可点。桌面 + 浅色/深色双主题都要能看清（button 自带底色/字色，别默认深底）。

## 落点
- backend：`services/retrieval_router.py`（解析页码）、`services/material_retrieval_backend.py`（若 chunk 已带 page）、prompt 组装处（自己 grep 找到后说明位置）、回答收尾处。
- frontend：`src/ui/controls.tsx`（Cite）、消息渲染组件（自己 grep `chat_messages` 渲染链路）。

## 禁止
- 禁止 `git commit/push/reset/checkout`，禁止 `docker`，禁止重启线上容器（本地 dev 可以起，但要说明端口）。
- 禁止改检索召回策略/分数/去重（并行任务在改 `retrieval_router.py` 的融合段，你只在返回后加 metadata 或在其外层包一层，别动融合逻辑）。
- 禁止用 LLM 二次校验（不许加额外模型调用）。

## 验收（必须贴真实输出）
1. 单测：`python -m pytest tests/ -q -k "page_span or citation"` 全绿，覆盖 `[第 254 页]`、`[第 15–23 页]`、多页 `[第 16 页][第 17 页]`、无页码 四种输入。
2. 真实检索（DB 在容器里，**只读例外**：允许 `docker exec maieutor-db-1 psql -U postgres -d study_assistant -tAc "..."` 做 SELECT，允许 `docker exec maieutor-backend-1 python - <<'PY' ... PY` 跑只读脚本；禁止其它 docker 命令、禁止写库、禁止重启容器）。跑
   `RetrievalRouter(...).search('再流焊 温度曲线', user_id=2, top_k=5)`，打印每条 `(source_id, page_from, page_to)`，证明页码来自真实 chunk。
3. 校验生效：构造含 `[[P.999]]` 的回答文本走校验函数 → 必须被降级；含合法页 → 保留。贴函数调用输出。
4. 前端：`npm run build` 通过；headless（端口自定，别占用 3001）打开一条带引用的真实消息，截图或断言 `cite` 元素存在且点击后 URL 含 `page=`。

## 交付
回复里给：改动文件清单 + 关键 diff + 上述四段真实输出。不要写计划，不要问问题，做完再回。
