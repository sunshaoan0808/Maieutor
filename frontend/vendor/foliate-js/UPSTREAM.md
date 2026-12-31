# foliate-js (vendored)

- 上游：https://github.com/johnfactotum/foliate-js
- 固定 commit：`78914aef4466eb960965702401634c2cb348e9b1`
- 许可：MIT（见同目录 LICENSE，版权归 John Factotum）
- 文件白名单：epub.js、epubcfi.js、progress.js、overlayer.js、text-walker.js、paginator.js、search.js、LICENSE
- 由 `frontend/scripts/sync-foliate.mjs` 生成，**不要手改本目录**。
- 为什么不含 `view.js`：它带 `./vendor/zip.js`、`./vendor/fflate.js`、`vendor/pdfjs/*` 等动态 import，
  是给「全家桶阅读器」用的；我们只要 EPUB 解析 + CFI + 分页，自己写 React 外壳更可控。
