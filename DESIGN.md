# 启问 Maieutor 界面约定

界面采用「暖纸与炭墨」的视觉语言：浅色暖纸面（`#F4F1EA`）、炭墨单色操作（`#171614` / 深色 `#EEEAE2`），并以朱砂红（活跃与提示）、暖琥珀（证据）和鼠尾草绿（掌握度）承担克制的语义角色。默认浅色，提供深色与跟随系统。页面围绕下一步学习行动组织，证据和来源按需展开。

## 颜色与组件

- 颜色、字体、间距、圆角、阴影、动效时长和层级统一定义在 [`frontend/src/design/tokens.css`](frontend/src/design/tokens.css)。浅色使用 `:root`，深色使用 `:root[data-mx-theme='dark']`；组件通过 `--mx-*` 变量引用，避免复制调色板。
- 背景按 `canvas`、`sunken`、`surface`、`raised` 区分层次。正文和说明使用 `text`、`text-2`、`text-3`；`text-4` 只用于禁用和装饰信息。
- 炭墨 `ink` 用于主要操作、选中状态与高对比强调；朱砂红 `live` 专用于活跃、进行中状态、输入光标与聚焦提示（`--mx-focus-color`）；暖琥珀 `evidence` 用于来源与证据高亮；鼠尾草绿 `m1` 至 `m5` 表示五级掌握程度。成功、警告、错误使用对应的语义色。
- 页面标题和长文阅读使用衬线字体，操作界面使用无衬线字体，代码使用等宽字体。圆角按控件、卡片、弹窗等角色选用。
- 全局基础样式位于 [`frontend/src/design/base.css`](frontend/src/design/base.css)，通用组件位于 `frontend/src/ui/`，业务样式使用各功能目录的 CSS Modules。笔记和计划共用 `ui/markdownEditor.css` 的 `.mx-md` 编辑器皮肤。
- 旧版 `frontend/src/index.css` 已清理删除，全站样式统一由 `frontend/src/design/tokens.css` 与 `frontend/src/design/base.css` 驱动。所有路由页均已使用 `src/features/` 中的新页面，不再经过 Ant Design 主题边界。
- 本地存储键 `theme_mode` 保留 `warm`（浅色）、`dark`、`system`。`themeStore` 在首屏前设置主题，并响应系统偏好与其他标签页的变更。

## 交互

- 新页面复用 `src/ui/` 的按钮、表单、布局与 Radix 弹层组件，图标使用 Lucide。页面通过 `usePageChrome` 配置外壳标题和操作，不再自带全屏顶栏、旧侧栏或返回工作台行。
- 悬停、按压和展开使用 `--mx-t-*` 与 `--mx-ease*`。动效可被快速操作打断，收起内容立即退出键盘焦点序列。
- 遵循系统减少动态效果设置；禁用、加载中的按钮不触发点击特效。
- 手机侧栏覆盖展开，Escape 或背景点击关闭，不覆盖桌面的展开偏好。
- 沉浸模式和侧栏由 `AppShell` 管理，切换不重置聊天和草稿；弹窗、下拉菜单优先处理 Escape。
- 浮层通过根节点上的主题变量保持配色一致。下拉菜单、选择器和 Popover 的层级高于弹窗，Toast 与 Tooltip 更高，统一引用 `--mx-z-*`。

## 验收

同时检查浅色、深色、桌面与手机布局，以及按钮悬停、禁用、面板展开、输入框聚焦、加载和空状态。检查长标题、长链接及窄屏弹窗是否溢出，并启用系统减少动态效果设置复查动效。

验收应打开 `App.tsx` 中的实际路由。原型和旧首页验收脚本已清理；`frontend/scripts/selftest-ui.mjs` 仍需在 CI 阶段改成新路由冒烟测试，不能替代完整的当前路由验收。代码检查使用 `cd frontend && npm run build`、`npm run lint`，行为回归优先运行 `src/features/` 中对应的测试。
