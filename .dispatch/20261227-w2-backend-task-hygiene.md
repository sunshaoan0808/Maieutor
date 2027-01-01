# 20261227-w2 后端：任务章节回退、弱项清洗、重复草案与语录

工作目录：`/root/wt-maieutor-w2`（git worktree，分支 fix/20261227-w2）
禁止：任何 git 命令、docker 命令、改生产数据库、改白名单之外的文件。

## 白名单
- backend/app/routers/goals.py
- backend/app/routers/motivation.py
- backend/app/services/agent_service.py
- backend/app/services/study_plan_agent.py（存在才改）
- backend/app/services/today_primary_action_service.py 禁止改
- backend/tests/test_20261227_task_hygiene.py（新建）

## 背景缺陷（已实测）
1. goal tasks 返回里 `chapter_id` / `chapter_title` 可能为 null，只留 `source_ref.chapter_id`；前端无法给每个任务挂"去学这一讲"链接。（生产库数据已由主控回填 chapter_id，但接口需要回退逻辑防复发。）
2. `wrong_questions.knowledge_point` 有脏值 "max"、整章标题 "第3 章　核心工艺"、空值；后端弱项/今日草案直接拿来生成 "专项练习：max"，需要源头清洗。
3. 今日页"任务草案"把已经存在的 pending 任务（tasks 16/17，标题与草案完全一致）又提议一遍，点确认会重复建任务。
4. 今日页语录 "不要因为走得太慢而停下脚步。— 孔子" 出处误标。

## 必须实现
1. **goal tasks 章节字段回退**（goals.py）：返回每个 task 时 `chapter_id = task.chapter_id or source_ref.get('chapter_id')`，有 chapter_id 时解析并返回对应 chapter_title；无章节能保持 null。别改已有字段含义。
2. **弱项 knowledge_point 清洗**（agent_service / study_plan_agent）：
   - 在从 WrongQuestion 构建弱项 / weakness_drill / 今日草案的地方统一清洗：trim、合并空白；丢弃空串、`len<4`、匹配 `^第\s*\d+\s*章` 的整章标题、以及黑名单 {"max","min","null","none","unknown","todo","test","n/a","其他","未知"}（大小写无关）。
   - 同名弱项去重合并，别让脏值生成"专项练习：…"标题。
   - 测试保证 "max" 与 "第3 章　核心工艺" 不会产生草案/弱项。
3. **重复任务草案**：
   - 在生成 brief/next_actions 的 weakness_drill/专项练习/今日最小行动草案时，如果该 goal 已有 status 为 pending/in_progress 且归一化标题相同（或弱项主题相同）的 Task，就不要再下发该草案（或直接复用现有任务）。
   - 找到草案确认写入任务的后端入口（`create_task` 确认路径），确认时同样做幂等：同 goal + 同归一化标题 + 未完成任务已存在则返回现有任务，不新建。
   - 测试覆盖：已有 pending "专项练习：X" 时不再出现草案 / 确认不产生第二条任务。
4. **语录出处**（motivation.py）：把该条语录作者从 "孔子" 改为 "佚名"（查不到可靠出处）；如有相关测试同步更新。
5. **测试**：新建 `backend/tests/test_20261227_task_hygiene.py` 覆盖 1、2、3 的纯函数或 service 级行为（按现有测试写法，可用 mock/session）。跑 `cd backend && /root/.venvs/maieutor-m1/bin/python -m pytest -q tests/test_20261227_task_hygiene.py -p no:cacheprovider` 并跑涉及的旧测试。

## 交付
中文简报：文件/函数、测试真实输出、风险点。不要大段 diff。
