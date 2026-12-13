-- 回填 retrieval_projection_chunks 的页码列（幂等，只补 page_start IS NULL 的行）
-- 背景：命中分块长期 page_start/page_end 全空（2033 行 0 有值），页码只能靠
-- excerpt 里的 `[第 N 页]` 文本兜底解析；结构化页码缺失会让引用校验在
-- 长分块（正文跨页、摘录被截断）时少给页码。
-- 回填口径：取该分块全文里出现的 `[第 N 页]` 标记的最小/最大值，作为 page_start/page_end。
-- 运行：docker exec maieutor-db-1 psql -U postgres -d study_assistant -f /tmp/backfill_projection_pages.sql
-- 备份先行：pg_dump -t retrieval_projection_chunks --data-only | gzip > rpc-backup.sql.gz

WITH pages AS (
  SELECT id,
         MIN(p) AS p_start,
         MAX(p) AS p_end
  FROM (
    SELECT id, (regexp_matches(text, '\[第 (\d+) 页\]', 'g'))[1]::int AS p
    FROM retrieval_projection_chunks
    WHERE page_start IS NULL
  ) s
  GROUP BY id
)
UPDATE retrieval_projection_chunks t
SET page_start = pages.p_start,
    page_end   = pages.p_end
FROM pages
WHERE t.id = pages.id;

-- 校验：select count(*) total, count(page_start) with_start from retrieval_projection_chunks;
-- 2026-12-13 实测：2033 total / 1729 with_start（余 304 行无页码标记，多为非 PDF 来源）。
