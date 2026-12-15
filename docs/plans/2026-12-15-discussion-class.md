# 讨论课（群聊升级）：翻书 / 联网 / 参考出处 / 今日算力

> **For Hermes:** 用 subagent-driven-development 逐任务执行；每个 Task 独立 commit。

## 背景

现有 `/recess/group` 只是结课回顾的只读闲聊（`lesson_wrapups.group_lines`）。本次按 Socratopia 6.2 讨论课补齐：
1. 能向同伴提问；知识型问题先「伙伴们在翻书…」（检索用户资料/书城），必要时「伙伴们在上网查…」。
2. 回复下挂「参考：《书名》」（只列真正用到的书），点开定位到被引段落。
3. 顶栏「今日」显示当天群聊算力，按东八区零点清零。
4. 群聊不写学习进度，算力不计入学习报告时长（只落独立 `lesson_discussion_turns` 表）。

## 契约

### 数据
新表 `lesson_discussion_turns`（模型 `LessonDiscussionTurn`）：
`id, user_id, material_id, chapter_id, question(Text), lines(JSON), citations(JSON), tokens_used(Int default 0), model(String 120), created_at(DateTime)`。
索引 `(user_id, chapter_id)`、`(user_id, created_at)`。迁移 `20261222_107_lesson_discussion`（down_revision `20261221_106_worlds`）。

### 接口
`GET /api/lessons/chapters/{chapter_id}/discussion`（需登录、校验章节归属）
```json
{
  "chapter_id": 39,
  "title": "SMT 表面贴装工艺",
  "ready": true,
  "lines": [{"speaker":"阿简","text":"…","kind":"speech"}],
  "turns": [{
    "id": 1,
    "question": "回流焊温度曲线怎么定？",
    "lines": [{"speaker":"老周","text":"…","kind":"speech"}],
    "citations": [
      {"kind":"book","title":"SMT 核心工艺解析","quote":"…","material_id":12,"page_no":45,"url":null},
      {"kind":"web","title":"…","quote":"…","material_id":null,"page_no":null,"url":"https://…"}
    ],
    "tokens_used": 1234,
    "created_at": "2026-12-15T00:00:00Z"
  }],
  "today_tokens": 4321,
  "today": "2026-12-15"
}
```
- `lines` 来自 `lesson_wrapups.group_lines`；`turns` 该章最近 50 条按 id 升序。
- `ready` = 有闲聊或有 turns；`today_tokens` 为该用户当天（UTC+8）全部章节的 `tokens_used` 之和；`today` 为 UTC+8 的 `YYYY-MM-DD`。

`POST /api/lessons/chapters/{chapter_id}/discussion`，body `{"question": "..."}`（strip 后 1–500 字，否则 422）。
返回 `text/event-stream`（`X-Accel-Buffering: no`），帧为 `data: {json}\n\n`：
- `{"event":"stage","stage":"reading_books"}` 立即发（同时开始翻书检索）
- 命中不足/时效问题时发 `{"event":"stage","stage":"searching_web"}`
- 成功：`{"event":"result","turn":{...},"today_tokens":4321}`（先落库再发）
- 失败：`{"event":"error","message":"同伴们没能答上来，请再试一次"}`，不落半截。

### 生成
- 书本检索：`create_material_retrieval_backend(db, mode="keyword")` + `MaterialSearchScope(user_id=user_id)`，top_k=6；命中带 material_id/title/page_start/text。
- 联网：无书本章节命中，或问题含 `最新|今天|今年|现在|最近|新闻|价格|行情|天气|实时|current|latest|today|news|price` 时调用 `search_web(question, limit=4, timeout=6)`，失败吞掉继续无联网答案。
- 同伴名单复用激活世界三同伴（`lesson_wrapup_service._roster` 或抽公共函数），生成 3–5 条、至少 2 个说话人、每条 8–200 字，JSON 输出 `{lines, used_books, used_web}`；校验非法重试一次后发 error。
- 引用由服务端按模型实际 `used_*` 下标从真实检索结果生成，模型不能自造书名/URL；`quote` 截 160 字。
- `tokens_used` 取 `provider.get_last_usage()["total_tokens"]`（`FailoverProvider` 需转发 `get_last_usage`/`clear_last_usage`），取不到为 0。

### 前端（`/recess/group`）
- 顶栏：标题「群聊」+ 右侧「今日算力 N」（千分位，N=0 也显示）；保留 `generated_at` 的 HH:MM。
- 消息流：原有 `lines` 逐条浮现；历史 turns 显示用户问题（右对齐气泡）+ 同伴回复（同头像气泡）+ 引用行「参考：《书名》」chips。
- 点书籍 chip → `/materials?page=<page_no>&id=<material_id>`（无页码只带 id）；网页 chip → 新窗口打开 url。
- 底部输入框：textarea placeholder「问同伴一个问题…」，发送按钮；Enter 发送、Shift+Enter 换行，1–500 字，pending 禁止重复提交；流式阶段文案「伙伴们在翻书…」/「伙伴们在上网查…」；完成后新 turn 追加并重播浮现。
- 390px 不横向溢出；浅/深主题都只用 `--mx-*` token；只读空态延续「这里很安静。同伴们下课后才会来。」。

## 任务
- T1 后端：模型/迁移/服务/流式接口/测试（`.dispatch/disc-1-backend.md`）
- T2 前端：API + 讨论页 + 样式 + 测试（`.dispatch/disc-2-frontend.md`）
- T3 总控：独立 gate、真实接口验收、commit（不 push、不部署）
