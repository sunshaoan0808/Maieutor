# 任务 CB2-P0-3：检索融合去重（同一段资料进上下文两次）

## 背景（已实测，不用你再复现现象，直接改）
容器内实测：
```
RetrievalRouter.search('再流焊 温度曲线', user_id=2, top_k=3)
→ 3 条，material_id=9 的第 1 条 metadata 有 backend（Chroma 向量路），
  第 3 条 metadata 有 retrieval_backend（关键词路），excerpt 逐字相同，chunk_index 不同
```
即向量路与关键词路各自命中同一 chunk，融合阶段没按文本去重。`RAG_TOP_K=5` 时有效证据 5→4 条。

## 契约（只做这一件事）
在 `backend/app/services/retrieval_router.py` 的融合结果**返回前**加去重：
- 键 = `sha1` of `re.sub(r"\s+", "", excerpt)`（去所有空白后哈希，避免页码标记位置差异）。
- 重复时保留一条：优先 `score` 更高的；score 相同则优先 metadata 里有 `rrf_score`/更多后端融合标记的那条（说明它已被融合）。
- 保留的那条写 `metadata["duplicate_of"] = [<被丢掉的 chunk_index 列表>]`，`metadata["dup_count"] = n`。
- 不改 `RetrievalHit` 结构、不改排序规则（去重后再按原顺序输出）、不动 `search_with_diagnostics` 的统计字段语义。
- 页码集合（`page_from/page_to` 若已存在）取并集合并到保留项。

## 落点
- `backend/app/services/retrieval_router.py`（唯一业务文件）。
- 新增单测 `backend/tests/test_retrieval_router_dedupe.py`：构造两条 excerpt 相同（空白/换行不同）的 hit，断言输出 1 条且 `dup_count==1`；构造 excerpt 不同的，断言不去重；构造同文本不同 score，断言保留高分那条。

## 禁止
- 禁止 `git commit/push/reset/checkout`，禁止 `docker` 任何命令，禁止重启容器或服务。
- 禁止改 `RAG_TOP_K`、阈值、前端。
- 不许把去重做成"同 material_id 只留一条"（同一资料不同页是合法证据，只按文本去重）。

## 验收（必须贴真实输出）
1. `cd /root/Maieutor/backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/test_retrieval_router_dedupe.py -q` 全绿。
2. 真实库复跑（DB 在 127.0.0.1:5432，连接串见 `backend/.env*`，自行读取勿外泄）：
   ```
   /root/.venvs/maieutor-m1/bin/python - <<'PY'
   import asyncio,sys; sys.path.insert(0,'.')
   from app.database import async_session_maker
   from app.services.retrieval_router import RetrievalRouter
   async def main():
       async with async_session_maker() as db:
           hits = await RetrievalRouter(db).search('再流焊 温度曲线', user_id=2, top_k=5)
           print(len(hits))
           for h in hits: print(h.source_id, h.metadata.get('chunk_index'), h.excerpt[:40].replace('\n',' '))
   asyncio.run(main())
   PY
   ```
   要求：无两条 excerpt 去空白后相同；条数必须减少到不重复的数（若原 3 条 → 2 条）。把输出原样贴进交付说明。
3. 回归：`pytest tests/ -q -k "retrieval or router"` 不许出现新的失败（改前若有失败，先记录改前基线）。

## 交付
回复里给：改动文件 + 关键 diff 片段 + 上述两段真实输出 + 「改前/改后条数」对比。不要写计划，不要问问题，做完再回。
