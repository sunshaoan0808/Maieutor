# 2026-10-10 F 批次：AI 模型请求参数兼容

状态：**F1–F4 代码已实现、专项回归通过；后端全量回归待最终验收；未部署，需用户确认。**

## 实施范围

- F1：`backend/app/ai/request_params.py` 集中决定温度、采样参数与输出长度的协议字段；13 个现有请求写入点接入。遇到针对参数的上游 HTTP 400，最多自动补偿一次，并按「协议 + Base URL + 模型」进程内缓存结果；流式收到任一事件后不再重试。
- F4：Claude HTTP 流式错误响应先 `await response.aread()` 再抛异常；公共错误提取对未读取的响应流安全降级。
- F3：未显式设置上限时，推理模型默认 16000 tokens，普通模型保持 4096；保留用户已有上限。Claude 思考模型 HTTP 超时提高至 300 秒；OpenAI SDK 使用已有长读超时。识别 Claude `max_tokens`、OpenAI Chat `length`、Responses `incomplete`（另外覆盖 Gemini 的 MAX_TOKENS），对话末尾添加可见的「回答被截断，可以说『继续』」提示。
- F2：仅针对**新账号预置**清空五家供应商默认模型；已有账号数据不变。未选模型时在对话及连接测试明确提示；复用前端已有模型查询、勾选和手动输入能力。推荐型号集中于 `backend/app/ai/recommended_models.py`，仅当该模型真实出现在用户供应商返回的模型列表时才标注「推荐」。

## 兼容规则摘要

| 类型 | 温度 | Chat Completions 输出字段 | 其他协议 |
| --- | --- | --- | --- |
| Claude 4.7+、Fable、Mythos | 不发 | max_tokens | Messages 使用 max_tokens |
| OpenAI o1/o3/o4、GPT-5 系列 | 不发 | max_completion_tokens | Responses 使用 max_output_tokens |
| Gemini 3+ | 不发，保留服务端默认 1.0 | max_tokens（若走兼容协议） | 原生 Gemini 使用 max_output_tokens |
| 其他（如 GPT-4o、DeepSeek、Qwen、Claude 4.6 / Haiku 4.5） | 照常发送 | max_tokens | 对应协议使用各自字段 |

模型别名兼容中转商前缀、[1m] 后缀、点/连字符版本号，避免 GPT-4o 误识别。

## 验证及限制

- 新增 `backend/tests/test_ai_request_params.py`：**17 passed、51 subtests passed**；旧流式持久化加新测试合计 **27 passed**。
- 前端：`npx tsc --noEmit` 通过；`npm run lint` 通过；`npx vitest run --maxWorkers=2`：**478 passed（78 文件）**。
- 默认 `npx vitest run` 曾因服务器工作线程耗尽（EAGAIN）中断，减少 worker 后通过；属于执行环境资源问题。
- 后端全量回归：正在验收，按完成后的真实输出补记。
- 未使用真实上游测试 Key，因此只跑了模拟上游和 API 参数体测试；**没有触碰线上容器、数据库或部署。**

实施与 §2-F 不同之处：原有前端已经支持模型列表查询、勾选及手动输入，因此不重复开发，只加推荐标签；流式截断提示通过已有 SSE 内容事件传给客户端，保证现有客户端可显示且保存。
