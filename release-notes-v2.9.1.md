# 启问 Maieutor v2.9.1 发布说明

- 版本：`2.9.1`
- 安装包：`Maieutor-Setup-2.9.1.exe`
- 发布时间：2026-12-12T18:39:15+08:00

## 更新内容

## v2.9.1

- `POST /api/materials/create` 新增可选 `page_count`：端侧（瘦壳）从 PDF 抽好文本再上传时可直接声明页数，阅读器按页跳转不再失效；`page_count` 非法（0 或超大）返回 422
- 瘦壳补齐端侧 PDF 导入（PDFBox-Android 端侧抽文本 → 一次提交）与朗读 MediaSession 前台服务（通知栏可暂停/停止，动作回注 Web）

安装包：`Maieutor-Setup-2.9.1.exe`
