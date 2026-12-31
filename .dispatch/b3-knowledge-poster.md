# 任务：每章知识海报（P2，1080×1440 服务端排版，文字不交给模型画）

## 背景与关键决策
`docs/plans/2026-12-10-ai-butler-borrowables.md` 第 116 行起有完整设计：
- zen 池里**没有图像模型**，所以**不弹出图 API**；
- 文字由服务端用 PIL 排版绘制（保证 100% 可读），模型只负责把章节正文提炼成结构化要点（JSON）。

## 已实测的环境事实（直接用，不要重新踩坑）
- 容器内 `Pillow 13.0.0` 可用；**系统无中文字体**（`fc-list | grep -c cjk` = 0）。
- 已实测可用字体：Noto Sans SC 可变字体（OFL 授权），17.7MB，PIL `truetype` 直接加载，中文渲染正常：
  `curl -sL -o backend/app/assets/fonts/NotoSansSC.ttf 'https://raw.githubusercontent.com/google/fonts/main/ofl/notosanssc/NotoSansSC%5Bwght%5D.ttf'`
  同目录写一份 `backend/app/assets/fonts/OFL-NotoSansSC.txt`（字体授权说明 + 来源 URL）。
- 章节切分现成：`backend/app/services/deepread_sections.py::split_sections(content, chapters)` 与 `section_text(content, section)`；
  读 `backend/app/routers/deepread.py::_load_sections` 照它的写法取 sections。
- 模型调用现成：`AIProviderFactory.create_provider(db=db, user_id=user_id)`，用法见
  `backend/app/services/deepread_pipeline.py::_call_with_retry`。
- 数据目录：`backend/app/utils/paths.py::get_data_dir()`。

## 铁律（违反即失败）
- 禁止 `git commit / push / reset / checkout / stash / rebase / merge`；禁止任何 `docker` 命令；禁止读写 `.env`。
- 不改版本号 9 处；不动 `frontend/dist`；不改既有测试断言。
- **不要**把海报文字交给模型画（那会出乱码/错字）；模型只输出 JSON 要点。
- 必须真跑测试并贴真实输出。

## 后端
1. 字体落盘：`backend/app/assets/fonts/NotoSansSC.ttf`（用上面的 curl 命令下载，确认 `ls -l` 约 17.7MB）+ `OFL-NotoSansSC.txt`。
   在 `backend/Dockerfile` 里确认 `COPY . .` 已经把这目录带进镜像（现在有），**不要**额外加 apt 安装。
2. 新增 `backend/app/services/poster_service.py`：
   - `POSTER_SIZE = (1080, 1440)`
   - `async def build_poster_outline(ai, title: str, text: str) -> dict`：调模型返回
     `{"title": str, "points": [str, ...] (3-6 条，每条 ≤ 28 字), "terms": [{"term": str, "desc": str}, ...] (0-4 条)}`；
     prompt 明确「只输出 JSON，不要解释」，用 `json.loads` 解析（复用 `deepread_pipeline._parse_json` 的容错思路）；
     模型失败/超时 → 降级 `fallback_outline(title, text)`：按中文句号切句取前 5 条 ≤28 字作为 points，terms 为空，**不抛异常**。
   - `def render_poster(outline: dict, *, footer: str, theme: str = "light") -> bytes`：
     - PIL 纯排版：顶部小标签「知识海报」+ 资料标题（自动折行，≤2 行）、章节大标题（字号 64，折行 ≤2 行）、
       要点列表（字号 40，行距 1.8，每条带圆点，超出画布截断并保证不出界）、术语区（字号 30，灰底卡片）、
       底部页脚 `footer`（字号 22，灰色）；
     - 边距 72px，返回 PNG bytes；文字必须用 `ImageFont.truetype(字体路径, size)`，禁止默认字体（中文会方块）；
     - 尺寸必须严格 1080×1440。
   - `def poster_path(material_id: int, section: int) -> Path`：`get_data_dir() / "posters" / f"{material_id}_{section}.png"`（父目录 mkdir）。
3. 新增路由 `backend/app/routers/posters.py`（`prefix="/api/materials"`）：
   - `POST /{material_id}/poster?section=N`：取资料（归属校验，非本人 404）→ 取 sections → 越界 400 →
     已有缓存文件直接返回 `{"available": true, "cached": true, "url": ..., "width":1080,"height":1440}` →
     否则模型提炼 + 渲染 + 落盘，返回同结构 `cached:false`；模型/渲染异常返回 502 带中文 message，不 500 traceback。
   - `GET /{material_id}/poster?section=N`：文件存在返回 `FileResponse(media_type="image/png")`，不存在 404。
   - URL 统一 `/api/materials/{material_id}/poster?section=N`。
   - 在 `backend/app/routers/posters.py` 末尾导出一个 `router`；**不要改 `backend/app/main.py`**（由主控统一接线，
     避免与并行任务冲突）。请在交付说明里写明「需要在 main.py 增加：`from app.routers import posters` 与
     `app.include_router(posters.router, tags=["知识海报"])`」。
4. 新增 `backend/tests/test_poster_service.py`：至少 6 条断言
   - `render_poster` 产物尺寸 1080×1440；
   - PNG 可被 `Image.open` 打开、模式 RGB；
   - 有墨迹：非白像素占比 > 2%（证明真画了字，用现有 dark-ratio 思路）；
   - `fallback_outline` 在给定长正文时返回 3-5 条 points 且每条 ≤28 字；
   - 中文可读性：用 Noto 字体时，渲染「知识海报」四字的裁剪区域非白像素 > 0；
   - 字体文件缺失时抛 `RuntimeError` 且 message 含字体路径（用 monkeypatch 指向不存在路径）。
5. 新增 `backend/tests/test_poster_router.py`：≥4 条（缓存命中 cached=true、越界 400、别人资料 404、GET 缺文件 404）。
   模型调用用 monkeypatch 假 provider，不要真打外网。

## 前端
- 新建 `frontend/src/services/posterApi.ts`：`generatePoster(materialId, section)` / `posterUrl(materialId, section)`（同一个 URL，带上会话 cookie）。
- 新建 `frontend/src/features/materials/PosterPreviewDialog.tsx`（自包含弹层组件，props：
  `materialId`、`section`、`open`、`onOpenChange`；内部负责 POST 生成、loading、错误 message、`<img>` 预览、
  `<a download>` 下载）。**不要修改 `MaterialReader.tsx`**（由主控接线，避免与并行任务冲突）；
  在交付说明里写清「MaterialReader 章节菜单需要加一项：`<PosterPreviewDialog materialId section open onOpenChange />`
  + 一个触发按钮」以及你建议的插入位置（行号）。
- 新建 `frontend/src/features/materials/PosterPreviewDialog.test.tsx`：≥5 条断言（点生成调 POST、成功显示 img、失败显示 message、
  下载链接 href 正确、关闭回调）。

## 验收（必须贴真实输出）
1. `cd backend && env -u DB_PASSWORD -u SECRET_KEY -u DATABASE_URL /root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_poster_service.py tests/test_poster_router.py` → 贴 `N passed`。
2. 真图证据：`python -c` 用真实字体渲染一张样例存到 `/tmp/poster_sample.png`，打印 `size=... ink_ratio=... bytes=...`。
3. `cd frontend && npx tsc --noEmit -p tsconfig.json` → exit 0。
4. `cd frontend && npx vitest run src/features/materials/PosterPreviewDialog.test.tsx` → 贴结果。

## 交付说明
- 文件清单 + 每个文件职责；真实测试输出原文；`/tmp/poster_sample.png` 的尺寸/墨迹/体积数字；任何妥协明说（例如模型不出 JSON 时的降级效果）。
