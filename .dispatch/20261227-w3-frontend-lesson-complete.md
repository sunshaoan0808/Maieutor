# 20261227-w3 前端：无讲解包也能完成本课并进下一课

工作目录：`/root/wt-maieutor-w3`（git worktree，分支 fix/20261227-w3）
禁止：任何 git 命令、docker 命令、改白名单之外的文件。

## 白名单
- frontend/src/features/lesson/LessonPage.tsx
- frontend/src/features/lesson/LessonPage*.test.tsx（新建/修改）
- frontend/src/features/lesson/ 下的 css module（仅本页用到的）

## 背景缺陷（已实测）
课程 56 节只有 1 节有讲解包。LessonPage.tsx 约 1320-1390 行的结课区被 `{lesson && (...)}` 包住：没有 lesson 时页面只显示"本课还没有讲解包…生成本课讲解"，`完成本课` 按钮完全不出现，也没有"下一课"出口。课程"继续学"落到第40章正好没包，用户读完走不下去。

## 必须实现
1. **完成本课不再依赖讲解包**：把"完成本课 / 标记完成"操作移出 `{lesson && ...}` 条件，无 lesson 时也可见可点；保留"生成本课讲解"入口和已有生成逻辑。
2. **下一课出口**：完成本课后（以及已完成的课程）显示"下一课"链接，即使没有 lesson 也能进入下一章；最后一课维持原有结课/返回课程逻辑。
3. 不改变已有带 lesson 时的布局与行为；尊重现有 API 调用（完成接口本身若不需要 lesson 就不要新增后端请求）。
4. 不加多层嵌套弹窗，保持简洁。
5. **测试**：在 LessonPage 测试中覆盖：
   - lesson 为 null 时页面渲染"完成本课"按钮；
   - 点击完成调用原完成接口；
   - 完成后出现下一课链接。
   跑：`cd frontend && npx vitest run src/features/lesson/<测试文件>` 和 `npx tsc --noEmit`。

## 交付
中文简报：改了哪个组件/条件、测试真实输出、tsc 结果。不要大段 diff。
