# 消息未改字重发修复与 Antigravity 式实时思考/执行流改造（2026-12-27）

## 一、问题背景

1. **编辑消息未改字点击发送无反应**：用户在对话中点击「编辑并从这里重新提问」把它当作「重试/重新生成」使用，未改动文案直接点击「从这里重新提问」，页面关闭编辑框后没有任何响应。
2. **流式过程不透明、工具完成后提前折叠造成「卡死感」**：
   - 用户使用 `responses` 协议与 `gpt-6.2-sol` 等推理模型时，多步工具完成后页面把 `Agent 执行记录 5/5 步完成` 提前收起，只剩孤零零一行 `正在整理回复…`，期间看不到思考流、看不到长工具参数生成进度，甚至在长推理超过 300s 时触发 Nginx 空闲读超时断开。
   - 用户希望体验贴近 ChatGPT / Antigravity：在最终回答出来之前，思考过程与每一步工具调用及结果按时间线实时展开呈现（带实时耗时与步骤计数），**等真正开始输出最终回复或完成后，自动将全部思考与工具步骤收起为清爽的单行摘要条**，随时可点击展开复查。

## 二、根因定位

1. **编辑重发拦截**：`frontend/src/features/coach/Turns.tsx` 的 `UserTurn.submit` 写死了 `if (next && next !== message.content) onEdit?.(next)`，主动拦截了未修改文本的重新发送。
2. **后端思考流与过程透传缺失（4 层叠加）**：
   - `backend/app/ai/request_params.py` 的 `is_openai_reasoning_model` 仅识别 `o1/o3/o4/gpt-5`，漏掉了 `gpt-6+`（如 `gpt-6.2-sol`）。
   - `backend/app/ai/codecs/responses.py` 既未在推理模型请求中附带 `reasoning.summary = "auto"`（附带不支持时自动降级缓存），也未解析 `response.reasoning_summary_text.delta` / `response.reasoning_text.delta` / `response.reasoning_summary_part.done`。
   - `backend/app/ai/codecs/chat_completions.py` 仅处理 `delta.reasoning_content`，漏掉了 Ollama/OpenRouter/Grok 常用的 `delta.reasoning` / `delta.reasoning_text`；`gemini.py` 未在 `part.thought == True` 时发射 `ThinkingDelta`。
   - `backend/app/ai/turn_runtime.py` 忽略了 `ToolCallStart` / `ToolCallArgsDelta`（长思维导图参数生成 30–60 秒零回传），且在等待上游模型流时缺少 `heartbeat_interval` 心跳保活（导致 300s 触发代理 `proxy_read_timeout`）。
3. **前端提前折叠与碎片化展示**：
   - `TurnProcess.tsx` 在工具步全部完成后 480ms 即自动折叠，哪怕模型仍在思考下一轮或准备最终回答。
   - `ThinkingStep` 默认 `expanded = false`，流式思考阶段也被隐藏在折叠条里。

## 三、架构改造方案

### 1. 消息编辑重发（`Turns.tsx`）
- 去掉 `next !== message.content` 限制：只要 `next` 非空即触发 `onEdit(next)`（复用现有 `useChatController.editAndResend -> resend` 链路，末轮原地重生成、历史轮自动开分支重问）；空白时禁用提交按钮。

### 2. 后端全协议实时思考流、工具构思进度与上游流心跳保活
- `request_params.py`：`is_openai_reasoning_model` 扩展覆盖 `gpt-5` ~ `gpt-9`。
- `codecs/responses.py`：推理模型默认请求 `reasoning.summary = "auto"`，遇到不支持 `summary` 的中转站在零输出前自动剥离 `summary` 并缓存降级；实时解析 `response.reasoning_summary_text.delta`、`response.reasoning_text.delta`、`response.reasoning_summary_part.done` 为 `ThinkingDelta`。
- `codecs/chat_completions.py` & `codecs/gemini.py`：补齐 `delta.reasoning` / `delta.reasoning_text` 及 Gemini `part.thought` 的 `ThinkingDelta` 发射。
- `turn_runtime.py`：
  - 为上游模型流增加 `heartbeat_interval` 保活心跳，防止长思考撞 300s 代理读超时；
  - 同一轮已流式发射过 `ThinkingDelta` 时，跳过 `output_item.done` 的重复思考提取；
  - 在 `ToolCallStart` / `ToolCallArgsDelta` 阶段节流发送 `action_progress`（如 `正在生成「生成交互思维导图」（已生成 3.2 KB）…`），同时保留 `chat.py` 的 80ms 强持久化分片契约。

### 3. 前端 Antigravity 式统一工作区与最终回复自动收起
- `useChatController.ts`：记录本轮 `startedAt` 用于实时耗时计时；在 `onChunk` / `onThinkingDelta` / `onToolProcess` 到达时及时清理过期 `actionProgress`，并修复未建会话前 `onActionProgress` 被 `bgEntry` 拦掉的问题。
- `TurnProcess.tsx` & `Turns.tsx` & `executionTimeline.module.css`：
  - 新增统一 `AgentWorkTray` 组件：当本轮回复前置包含思考与/或工具执行步骤时，合并为一张 Antigravity 风格的可折叠工作卡片（顶部单行显示实时耗时 `已工作 14s` + 步骤胶囊 `5/5 步` + 折叠箭头）；
  - **工作期间保持展开**：按真实时间顺序实时流式展示每一段思考正文与每一步工具调用及结果，底部承接实时 `actionProgress`（长工具参数进度或综合整理状态），彻底消灭「折叠后孤零零转圈」的卡死感；
  - **真正开始输出最终回复或流结束时自动收起**：将全部思考内容与工具调用信息平滑折叠为顶部单行摘要条，正文区域干净聚焦；用户随时可点开查看完整轨迹。
  - `ThinkingStep` 同步升级为流式活跃时自动展开、结束后自动收起（未手动切换时）。
