# 更新日志

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循语义化版本。

## [2.9.4] - 2026-12-12

修扫描件 OCR 三重缺陷：图片被适配器丢弃、视觉拒答污染正文、免费视觉模型空返回。新增重试+备用视觉模型链、双语拒答守卫、脏缓存重识别。

## [2.9.3] - 2026-12-12

## v2.9.3

- 上传扫描件 PDF 不再得到空阅读器：抽不到文字（<200 字）时自动进 OCR 队列，`content_status=pending`，阅读器显示「正文还在解析」；可用 `MATERIAL_AUTO_OCR_ON_UPLOAD=false` 关闭
- App 内「导入 PDF」遇到扫描件不再判死：改为原样上传原件，由服务端识别，成功提示「已导入：xxx（扫描件，服务端识别中）」
- `version_bump.py --dry-run` 修成真 dry-run：只打印改动清单，不再改 `__version__`/`CHANGELOG`/manifest/notes
- 瘦壳构建加构建后自检：versionCode/versionName、签名指纹（现算比对）、`REQUEST_INSTALL_PACKAGES` 缺席，任一不符直接失败

## [2.9.2] - 2026-12-12

## v2.9.2

- 资料库「上传资料」菜单在 App 内多一项「导入 PDF（App 内直接提取）」，网页端不显示：入口跟着资料库走、登录后才有，不再有悬浮在 WebView 上的原生按钮
- 导入结果回传 Web：成功弹「已导入：xxx（n 页）」并自动刷新列表，失败按原因提示（未登录 / 扫描件 / 超 15MB）
- 瘦壳构建修两处硬伤：签名 key 移出 `build/`（原每次构建换签名，导致覆盖安装失败）、`javac` 失败不再被 `|| true` 吞掉（原会拿上一轮 dex 当成功）

安装包：`Maieutor-Setup-2.9.2.exe`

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
