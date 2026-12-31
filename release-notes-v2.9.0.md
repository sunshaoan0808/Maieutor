# 启问 Maieutor v2.9.0 发布说明

- 版本：`2.9.0`
- 安装包：`Maieutor-Setup-2.9.0.exe`
- 发布时间：2026-12-12T17:45:20+08:00

## 更新内容

## v2.9.0

- 朗读当前句高亮：`useSpeech` 接 `onboundary`，按句切分并把当前句用 CSS Highlight 标出（浅/深主题），且只朗读正文、不再念页头字数预估
- 公开壳版本接口 `GET /api/app/version?platform=android`：返回版本号 / versionCode / 下载地址 / 发布文案，瘦壳冷启动据此提示更新
- 发版文案流水线：`scripts/version_bump.py bump --notes-from-commits` 自动生成发布说明，清单不再沿用上一版文案
- 容器内发布清单读取修复：`MNEMOX_RELEASE_MANIFEST` + compose 只读挂载 `release-manifest`

安装包：`Maieutor-Setup-2.9.0.exe`
