# 上游合并自动审计

`scripts/audit_upstream_sync.py` 用于在上游合并后逐文件检查：上游从上次同步基线到上游 tip 改过的每个文件，是否真的进入了合并结果，以及 fork 本地改动有没有被整文件覆盖。

## 何时运行

推荐在**每次合并上游之后、提交之前**运行：

```bash
# 合并提交默认取 HEAD，自动读取第一父（合并前 fork）、第二父（上游 tip）和两者 merge-base
python3 scripts/audit_upstream_sync.py

# 目标不是双亲合并提交（比如后续补救提交、历史复核）时显式指定四个点
python3 scripts/audit_upstream_sync.py \
  --merge <合并/补救提交> \
  --ours-base <合并前 fork 提交> \
  --upstream <上游 tip> \
  --base <上游上次同步点/merge-base>
```

退出码：`0` 无严重问题；`1` 存在严重报告或代码冲突标记；加 `--strict` 时人工复核项也会使退出码非 0。`--json` 输出机器可读完整结果。

## 分类口径

- `UPSTREAM_CHANGE_DROPPED` / `UPSTREAM_ADDITION_DROPPED` / `UPSTREAM_ADDITION_MISSING` / `UPSTREAM_DELETION_DROPPED`：**严重**。上游改动、新增或删除完全没有进入合并结果，典型原因是对冲突文件整段 `checkout --ours`。
- `FORK_CHANGES_LOST_WITH_UPSTREAM_DELETION`：**严重**。上游删除文件，合并也删除，但 fork 合并前有未合并的修改。
- `MERGED_BOTH` / `DELETION_CONFLICT_*` / `FORK_EDITS_SUPERSEDED`：**人工复核**。双方都改过该文件，自动工具不能判断语义，需要逐个 diff 确认并集或确认上游已吸收 fork 改动。
- `UPSTREAM_CHANGE_TAKEN` / `UPSTREAM_ADDITION_TAKEN` / `CONVERGENT`：**通过**。
- `策略豁免`：命中 `scripts/upstream_sync_policy.json` 的 fork 自有覆盖文件，例如版本号、发布清单、fork 独立设置弹窗测试。每个豁免必须写明原因；不要用豁免掩盖真实的上游功能丢失。

脚本还会扫描 `backend/app`、`backend/tests`、`frontend/src` 里残留的 `<<<<<<<` / `>>>>>>>` 冲突标记。

## 局限性

脚本是**文件级三方对比**，不是语义证明：

1. 双方都改过的文件会被列为人工复核，即使合并结果已经正确并集，也需要人看一眼 `git diff`；
2. 文件级相等判断不能发现"文件里保留了一半上游改动、丢了一半"的情况，仍需抽查上游 release notes 对应的关键文案/接口；
3. 自动审计之后仍要走原有的验证闭环：`tsc --noEmit` → 定向/全量 vitest → 前端 build → 部署前 canary。

## 2027-01-01 v2.5.7 合并复核记录

用该脚本复核历史合并 `5f96173`（base `0bed035`、合并前 fork `034d6bd`、上游 `93575e0`）：438 个上游改动文件里检出 **33 个严重项**，其中包括后来人工发现的 25 个前端文件整段取 ours 问题；复核补救后的 `5b05da9` 在 5 条策略豁免下为 **0 严重项 / 0 冲突标记**。
