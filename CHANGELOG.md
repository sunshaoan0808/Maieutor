# 更新日志

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循语义化版本。

## [2.9.1] - 2026-12-12

## v2.9.1

- `POST /api/materials/create` 新增可选 `page_count`：端侧（瘦壳）从 PDF 抽好文本再上传时可直接声明页数，阅读器按页跳转不再失效；`page_count` 非法（0 或超大）返回 422
- 瘦壳补齐端侧 PDF 导入（PDFBox-Android 端侧抽文本 → 一次提交）与朗读 MediaSession 前台服务（通知栏可暂停/停止，动作回注 Web）

安装包：`Maieutor-Setup-2.9.1.exe`

## [2.9.0] - 2026-12-12

## v2.9.0

- 朗读当前句高亮：`useSpeech` 接 `onboundary`，按句切分并把当前句用 CSS Highlight 标出（浅/深主题），且只朗读正文、不再念页头字数预估
- 公开壳版本接口 `GET /api/app/version?platform=android`：返回版本号 / versionCode / 下载地址 / 发布文案，瘦壳冷启动据此提示更新
- 发版文案流水线：`scripts/version_bump.py bump --notes-from-commits` 自动生成发布说明，清单不再沿用上一版文案
- 容器内发布清单读取修复：`MNEMOX_RELEASE_MANIFEST` + compose 只读挂载 `release-manifest`

安装包：`Maieutor-Setup-2.9.0.exe`

## [2.8.0] - 2026-12-12

- （待补充）

## [2.7.1] - 2026-12-12

阅读器：原件模式阅读后自动续读页码

## [2.7.0] - 2026-12-12

阅读器：PDF 全文检索 + PDF 阅读位置续读（mode=pdf）

## [2.6.0] - 2026-12-12

错题本「编辑分类与标签」弹窗：手动锁定知识点/错因/标签，覆盖 AI 归类

## [2.5.0] - 2026-12-12

三层计划体系（月/周/日）、习惯感知 AI 规划器、扫描件懒 OCR 与文件夹脑图、章节预处理队列

## [2.4.0] - 2026-12-11

- 阅读四件套：阅读进度 / 书签 / 批注 / 高亮增强，原文锚点兜底定位
- AI 静默自动归类：记忆卡与错题自动打知识点 + 错因标签，支持手改锁定、标为误判移出、溯源原对话
- 更新检查改指自家发布清单，不再误报上游 v2.3.0 已发布
- 后端全量测试基线转绿（2990 passed），新增测试环境隔离与端口分配基建
- 新增版本号统一管理（scripts/version_bump.py）与一致性守卫测试
