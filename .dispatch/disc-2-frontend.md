# disc-2 前端：讨论课页（输入/翻书联网状态/参考出处/今日算力）

先读 `/root/Maieutor/docs/plans/2026-12-15-discussion-class.md` 的「接口」「前端」两节，严格按契约实现。

## 目标
把 `/recess/group` 的只读群聊升级成可提问的讨论课页：顶栏「今日算力」、输入框发送、SSE 阶段文案「伙伴们在翻书…」「伙伴们在上网查…」、回复下「参考：《书名》」chips（点击定位资料页）、历史 turns 渲染、390px 与双主题适配，组件测试全绿。

## 文件白名单（只准改这些）
- `frontend/src/features/recess/groupChatApi.ts`
- `frontend/src/features/recess/GroupChatPage.tsx`
- `frontend/src/features/recess/GroupChatPage.module.css`
- `frontend/src/features/recess/GroupChatPage.test.tsx`

**不许动 App.tsx/路由/其他页面**；需要改白名单外文件就停下报告。

## 必须遵守
- 禁止任何 git 命令；禁止打印任何 token/key；只改本目录（`/root/Maieutor`）。
- `getChapterDiscussion(chapterId)` 走 `apiFetch`；`askDiscussion` 用 fetch SSE：`POST /api/lessons/chapters/{id}/discussion`，`credentials:'same-origin'`，带 `Accept-Language`/`X-Mnemox-Locale`/`X-Mnemox-Time-Zone`/`X-Mnemox-User-Id`（参考 `apiClient.ts` 取 localeTag 和 `captureApiSession`），解析 `data: {...}\n\n`，回调 onStage/onResult/onError；流中断/非 2xx 抛错并可重试。
- 引用 chips：`kind==='book'` 文本 `参考：《${title}》`，点击 `navigate('/materials?page=${page_no}&id=${material_id}')`（无页码只带 id）；`kind==='web'` 用 `<a href={url} target="_blank" rel="noreferrer">` 显示 `title`。
- 浅色/深色主题只用 `--mx-*` token；头像/气泡复用现有参数；390px 不水平溢出；textarea/Enter/Shift+Enter/500 字上限/pending 防重复；保留原「同伴们正在回话…」逐条浮现逻辑。
- 空态保留「这里很安静。同伴们下课后才会来。」；加载失败有重试；`prefers-reduced-motion` 直接显示。
- mock 测试里不要依赖真实计时器长等，参考现有 `GroupChatPage.test.tsx` 的 fake/mock 方式。

## 验收（真实跑并贴尾部输出）
```bash
cd /root/Maieutor/frontend
npx tsc --noEmit
npx eslint src/features/recess
npx vitest run src/features/recess
```
测试覆盖：GET 空态/有 turns、今日算力渲染、发送后阶段文案切换、结果追加与引用 chip、书籍 chip 跳转 URL、网页 chip 外链、空问题禁用、500 字截断/429 字提示、pending 防重复、失败重试。

## 输出格式
- 改动文件列表
- API 函数签名/组件 props 实际值
- 质量门命令与真实尾部输出
- 未做/不确定/被阻塞项
