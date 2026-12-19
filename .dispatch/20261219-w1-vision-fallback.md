# 任务：W1 识图兜底（vision fallback）移植到启问 fork

你在独立 worktree `/root/dispatch/wt-backfill-w1`（分支 `backfill/w1-vision`，基线 `feat/focus-learning-flow` @ aa320ad）里工作。上游 ref 是 `origin/main`（a7f345c），可用 `git show origin/main:<path>` 读上游文件，**禁止** checkout 别的分支、**禁止** git commit/push、**禁止** docker、**禁止**改 `.env`。

## 目标
主对话模型是纯文本（如 `deepseek/deepseek-v4.1-flash`）而用户又附了图片时，当前 `ai/codecs/messages.py` 会把 `image_url` 块静默丢掉 → 模型根本看不到图。把上游的识图兜底能力补进来：先用 `vision_fallback` 路由，再退默认兜底模型，失败则如实告知"图片未能识别"并禁止编造。主模型本身支持视觉时保持原样不改。

## 允许改/新增的文件（白名单，其他一律不动）
1. 新增 `backend/app/services/vision_fallback_service.py`：直接复制上游同名文件
   `git show origin/main:backend/app/services/vision_fallback_service.py > backend/app/services/vision_fallback_service.py`
   先确认它 import 的 `app.ai.base.close_provider_safely`、`app.ai.recommended_models`、`app.utils.error_safety.safe_exception_summary`、`app.utils.provider_credentials.user_provider_key` 在本树都有。
2. `backend/app/ai/recommended_models.py`：加 `DEFAULT_VISION_FALLBACK_MODEL = "gpt-6.2-sol"`（位置照上游）。
3. `backend/app/routers/ai_settings.py`：`ROUTING_SCENARIOS` dict 增加
   `"vision_fallback": "识图兜底 (纯文本主模型)"`（放在 `pdf_ocr` 前，照上游）。
4. `backend/app/ai/factory.py`：把上游 `create_provider` 里 `canonical_scenario == "pdf_ocr"` 的视觉模型判定分支补进来（上游版本先查 `chat_main` 路由/连接判断 `model_supports_images(candidate_model)`，不支持时调 `resolve_vision_fallback_provider(db, user_id, primary_provider_name=...)` 并 `on_provider_selected` 后直接返回该 provider）。用 `git diff HEAD origin/main -- backend/app/ai/factory.py` 对照，**只搬这部分**；我们已有 `ensure_ai_budget`、`SCENARIO_ALIASES` 等本地改动要保留。
5. `backend/app/routers/chat.py`：在 `provider = await AIProviderFactory.create_provider(...)` 之后、`resolve_turn_tool_capabilities` / `plan_context_budget` 之前，插入上游同一段逻辑（上游 chat.py 约 2882-2930 行，用 `git show origin/main:backend/app/routers/chat.py | sed -n '2875,2940p'` 对照）：
   - 计算 `primary_supports_images`（`images_enabled(provider.model_profile)`，无 profile 时退回 `model_supports_images(provider.model)`）；
   - 当 `body.image_data` 非空且 `not primary_supports_images`：调 `describe_images_with_fallback(...)`，把 `messages[-1]` 替换为 `{"role":"user","content": 原文 + "\n\n[识图兜底转写...]\n..."}`（成功）或加 `vf.notice`（失败）；
   - 记录 `vision_fallback_notice` 字符串；若本文件最外层最终完成事件/save 负载处能自然带上 `notice` 就带（参照上游 line ~3109 `**({"notice": vision_fallback_notice} if vision_fallback_notice else {})`），找不到就跳过，不要硬造。
   - 保持我们现有 `_image_data_url`、`body`、`messages` 结构；无图或视觉模型时行为与现在逐字节一致。
6. `frontend/src/features/settings/sections/AISection.tsx`：在渲染路由场景说明的行里（搜索 `r.scenario === 'pdf_ocr'` 或路由场景列表），照上游 `git diff HEAD origin/main -- frontend/src/features/settings/sections/AISection.tsx` 给 `vision_fallback` 加中文 hint（如结构不同按我们组件风格适配，不改别的文案）。
7. 新增 `backend/tests/test_vision_fallback.py`：从上游 `backend/tests/test_vision_fallback_and_mindmap_tool.py`（`git show origin/main:...`）只取前两个用例（`test_modern_vision_capabilities_drop_legacy_models`、`test_vision_fallback_custom_priority_default_and_honest_degradation`），去掉 mindmap 用例和它的依赖 import；如果断言里依赖我们树没有的字段/表，按现有模型合理适配但不要删除核心断言（custom 路由优先、默认兜底、失败如实提示不编造）。

## 验证（必须真跑并把输出贴进报告）
```bash
cd /root/dispatch/wt-backfill-w1/backend
/root/.venvs/maieutor-m1/bin/python -c "import app.main"
/root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_vision_fallback.py tests/test_ai_settings_models.py
```
如果改了前端：
```bash
cd /root/dispatch/wt-backfill-w1/frontend && npx tsc --noEmit
```
再跑 `git status --short` 确认只改了白名单文件。

## 报告格式
- 改了哪些文件（`git diff --stat`）
- 每个文件做了什么（≤2 行）
- 测试命令的完整结果（passed/failed 数 + 关键失败原文）
- 已知风险 / 未做项
