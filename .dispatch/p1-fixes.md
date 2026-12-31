# P1 收尾派单（Maieutor 启元）— 只改下面 4 处

仓库：`/root/Maieutor`，分支 `release/safe-emrank-rag-fallback`，HEAD `3d7b31f`（已提交、已 push，工作区干净）。

## 铁律（违反即失败）
- **禁止** `git commit / push / reset / checkout / stash / rebase / add`；禁止 `docker` 任何命令
- **禁止** 读 `.env`、`.env.bak-*`、任何 key/token/连接串文件；不要在代码或日志里写密钥
- 只允许改这些文件（其它文件一改就算越界）：
  - `frontend/src/features/lesson/LessonPage.tsx`
  - `frontend/src/features/lesson/LessonPage.test.tsx`
  - `frontend/src/features/lesson/lesson.module.css`
  - `frontend/src/services/lessonApi.ts`
  - `backend/app/routers/lessons.py`
  - `backend/app/schemas/lesson.py`
- 项目是 **MIT**，不得引入 AGPL 依赖（尤其 PyMuPDF / PyMuPDF4LLM）。不新增任何 npm/pip 包。

## 四处要改的东西

### 1) 补上「记忆卡」入口在重进课时页时也能看到（前后端都动）
现状：`POST /api/lessons/chapters/{id}/cards` 生成记忆卡，但入口只在「完成本课」后弹出的完成卡里；重进 `/lesson/:goalId/:chapterId` 就再也找不到。

要做：
- 后端 `GET /api/lessons/chapters/{id}` 的返回体（`LessonDetail`）新增字段 `existing_cards: number`，值为该用户在该章 `anki_cards` 里 `tags` 含 `chapter:<id>` 的行数。注意：只在按 user 过滤的查询里加，别写成全表统计。
- schemas/lesson.py 对应加字段（默认 0，向后兼容）。
- 前端 `lessonApi.ts` 类型补 `existing_cards?: number`。
- `LessonPage.tsx`：课时正文区加一个不显眼的次级入口（放在「本课目标」卡下方或正文末尾都可以，别做成大按钮）：
  - `existing_cards > 0` 时文案「查看记忆卡（{n}）」，点击 `navigate('/cards')`
  - 否则文案「生成记忆卡」，沿用现有 mutation；生成成功后 toast 提示并让按钮变成「查看记忆卡」
  - **配色必须自带底色与文字色，浅色/深色主题都要能看**（用户主力是浅色主题手机）
- 顺手把 `LessonPage.tsx:188` 附近硬编码的 `toast.info('这些卡片已经生成过了')` 走 `tr()`（现有 i18n helper 就在该文件里，照抄同文件其它调用方式）。

### 2) 记忆卡到期时间改成「次日 06:00 (CST)」
现状：`backend/app/routers/lessons.py` 的制卡端点写 `due_at = now`，计划口径是次日 06:00 东八区。
- 改成：取当前 UTC 时间 +8h 得到 CST 的「今天」，再取次日 06:00，最后换算回 UTC 存库（naive UTC，和表里其它 `due_at` 一致）。
- 跨月/跨年要正确（用 `timedelta`，不要手拼字符串）。
- 只改制卡端点这一处；**不要**动 `review_schedule` 的错题到期逻辑（那部分已是对的）。

### 3) 教练抽屉的失败态
现状：AI 报错时抽屉里只有转圈，用户不知道发生了什么。
- 在 `LessonPage.tsx` 里悬浮「问教练」/划词「问教练」/完成卡复盘 这三条路径，都要能把错误显示出来：优先用现有的 companion/quick chat 组件自带错误展示；如果没有，就在抽屉宿主处加一条轻量错误提示（一句话 + 「重试」），**不要**新造一套全局 toast 栈。
- 前提：先读 `frontend/src/features/companion/` 现有实现，确认它是否已有 `error` 字段；有就直接接，不要重复造。

### 4) 测试
- `LessonPage.test.tsx` 至少补 2 个用例：① `existing_cards > 0` 时渲染「查看记忆卡」且点击跳 `/cards`；② `existing_cards` 缺省（undefined）时渲染「生成记忆卡」。（沿用该文件现有 mock 手法，别引入新依赖。）
- 后端 `backend/tests/` 下补/改用例覆盖 `existing_cards` 字段（跑测试的主体在宿主 venv，命令见下）。

## 验收（你必须自己跑完并把输出贴进最终报告）
```bash
cd /root/Maieutor/frontend && npx tsc --noEmit          # 必须 0 错
cd /root/Maieutor/frontend && npx vitest run src/features/lesson/LessonPage.test.tsx src/features/today/TodayPage.test.tsx
cd /root/Maieutor/backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/test_m3_review.py tests/test_lessons_api.py -q
```
（后端 pytest 若因缺依赖跑不起来，**如实报告**，不要假装通过。）

## 交付报告格式
1. 改了哪些文件、每个文件改了什么（一句话一条）
2. 四条验收命令的真实输出（贴关键行，不要只写「通过」）
3. 没做到/有疑问的点，直说
