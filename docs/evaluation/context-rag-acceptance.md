# Context / RAG 与 DI-2 验收指南

本轮优化在本地运行确定性工程测试；真实模型、真实问题与长期行为效果需要另行验收。DI-2 的当前状态以[路线图](../roadmap.md#02-后续产品主线动态用户理解与连续辅导2026-09-28)为准，不能用本指南中的 smoke 结果将它标为完成。

## 1. 无外部模型调用的演练

从项目 `backend/` 目录运行；下列 `venv/bin/python` 可替换为你的后端 Python 环境：

```bash
venv/bin/python scripts/evaluate_rag_quality.py \
  --dataset tests/fixtures/rag_quality_template.json \
  --mode smoke --split all \
  --output ../docs/evaluation/rag-quality-smoke.local.json
```

结果应为 `status=evaluation_recorded`、`quality_verdict=engineering_only`。演练用临时 SQLite、临时 Chroma collection 和确定性 embedding，不接触业务资料或生产索引。回答和人工评分保持空值。

## 2. AI 起草评测集，人工确认少量基准

复制 `backend/tests/fixtures/rag_quality_template.json` 到本地私有文件，例如 `/tmp/my-rag-quality.json`，替换其中的资料与问题。不要将个人学习记录或含密钥的报告提交到仓库。

- `provenance`：只有换成真实或经授权脱敏的数据后才填 `authorized_real`；只换真实模型，数据仍然是 `synthetic`。
- `query_provenance`：真实用户问题填 `real_user`，AI 拟题填 `ai_generated`，混合填 `mixed`；真实资料上的 AI 拟题不等于真实用户 Query。
- `annotation_author`：填写实际标注者，可以是 AI；`annotation_status=ai_draft` 表示待核对草稿。只有实际人工核对后才填 `human_reviewed`，并填写 `annotation_reviewer`。旧文件默认 `unverified`，不会自动视为金标准。
- `documents`：稳定 ID、原文、来源、版本。语料与模型配置变化后用新的报告比较。
- `cases`：真实问题、`dev/test`、同源问题的 `split_group`、类型标签、是否可由语料回答。
- `evidence`：能够支持答案的原文短片段与文档 ID；`grade=1/2/3` 表示相关程度。检索到文档但没有返回这段证据不会得到召回分。
- `required_points`、`forbidden_claims`：AI/人工评分用的必答要点和不可作出的结论；`reference_answer` 可选。

开发集用于调参，测试集用于最后比较。同一 `split_group` 或作为答案依据的同一文档不能跨两个集合。没有答案的问题使用 `answerable=false`、`evidence=[]`，不混入 Recall 的分母。

可以让 AI 先从授权资料起草 20～30 个问题、原文依据和预期要点，由用户查看并修正一小批基准，再逐渐加入真实使用中的问题。用户不必从空白逐题编写。仓库附带 [6 题项目资料草稿](rag-quality-project-draft.json)，其问题和标注均由 AI 起草，未人工确认，不能直接作为真实用户质量结论。题量只是启动工作量，不是充分质量保证。后续覆盖改写、中文/英文术语、长文档、跨资料综合、相似干扰、旧新版本冲突和无答案问题，为每类保留独立测试样本。

人工只确认部分题目时，整体仍保留 `ai_draft`；可将实际确认过的题目另存为小型校准集。评分规则和测试集确定后先冻结再比较基线/候选；根据失败结果修改过的测试题转入开发集，不能继续冒充未见过的独立测试。

## 3. 真实 Embedding 与回答评测

先在应用里配置 **RAG Embedding**，以及本人账号的 **chat_main 路由/可用默认 AI Provider**。Embedding 沿用现有进程级 RAG 设置；回答模型只读取 `--user-id` 所属账号的配置。`--user-id` 是后端用户 ID，不是用户名。

```bash
venv/bin/python scripts/evaluate_rag_quality.py \
  --dataset /tmp/my-rag-quality.json \
  --mode real --answers --user-id 1 --preflight \
  --output /tmp/rag-quality-preflight.json
```

预检查不调用 embedding 或生成模型；它只检查数据契约和配置能否装载，不能证明远端凭据有效。

配置就绪后运行：

```bash
venv/bin/python scripts/evaluate_rag_quality.py \
  --dataset /tmp/my-rag-quality.json \
  --mode real --answers --user-id 1 --split test \
  --max-model-calls 16 --max-embedding-calls 64 \
  --max-input-tokens 120000 --max-output-tokens 1500 \
  --output /tmp/rag-quality-real.json
```

真实模式会将文件中的语料/问题发给已配置的模型服务并产生调用。索引仍然临时隔离，不读取本人业务资料。省略 `--answers` 可以只运行真实检索。输入预算分别约束 embedding 和回答调用，模型调用失败也计入次数；embedding token 是估算，实际用量/费用未知时保留 `null`。回答供应商提供的实际 usage 单独记录。

报告包含数据 SHA-256、资料版本、分块和模型配置、逐题命中证据、Recall@5/10、MRR、chunk 级 NDCG@10、检索 P95、实际回答、上下文选入清单和调用账本。按 split/tag 分组，不以一个平均分代替困难场景检查。`embedding_degraded=true`、调用预算耗尽或回答失败的案例必须单独处理，不能当作成功。

## 4. AI 初评 + 人工抽检（推荐入口）

从第 3 节的实际回答报告继续运行；评审不重复检索或生成回答。报告现在保存模型实际收到的 `answer_context`，评审不能用其余未选中的检索结果替回答补证据。旧报告缺少这项时需重新生成回答，不能自动猜测其上下文。

```bash
venv/bin/python scripts/review_rag_quality.py \
  --report /tmp/rag-quality-real.json --mode ai --user-id 1 \
  --max-model-calls 32 --max-input-tokens 120000 --max-output-tokens 2500 \
  --output /tmp/rag-quality-ai-reviewed.json
```

默认使用本人 `chat_main` 配置；可用 `--provider-name <本人已配置的提供商名> --model <模型名>` 单独选择评审模型。推荐在条件允许时与回答模型分开，但不同模型不代表没有共同偏差；同模型运行会留记录。`--preflight` 只检查配置，不验证远端认证或质量。调用前限制次数、估算输入、输出和单次超时，失败也计入次数，不自动重试；每次运行有独立账本，费用未知保持 `null`。这是离线评测自己的预算，不代表供应商发票或线上全局额度。

脚本同时生成 `/tmp/rag-quality-ai-reviewed.html`，在浏览器打开即可：

1. 先查看问题、实际回答和来源，再展开 AI 的评分、简短理由、原文依据。
2. 待抽检项包含 AI 报错/不确定/低分、无效引用、生成失败及检索降级；另外从其余看似正常的结果中可复现地随机抽取 10%，至少 5 条（不足则全取），并补齐场景标签与有/无答案的覆盖。
3. 选择“认可 AI 初评 / 初评有误 / 仍需核查”，可附备注；填检查人后点击“导出已检查结果”。关闭页面前先导出，无需手改评分 JSON。

10%/5 条只是可调整的工作量起点，不是统计质量保证；首批数据少时可能全部进入抽检。`--sample-rate`、`--min-samples` 和 `--seed` 可设置抽样；扩大使用范围前应观察人工与 AI 的一致性，发现漏判就修订参考依据/评审规则并扩大抽查。风险样本与随机通过样本分别汇总，不能用偏向异常的抽样推算总体准确率。

把浏览器下载的文件放到实际路径后，无模型调用地汇总：

```bash
venv/bin/python scripts/review_rag_quality.py \
  --report /tmp/rag-quality-ai-reviewed.json \
  --review-decisions /tmp/mnemox-spot-checks.json \
  --output /tmp/rag-quality-audited.json
```

默认 `--mode offline` 也可单独重新生成查看页面。人工确认绑定问题、答案、实际上下文、参考依据和该次 AI 初评；它们变化后旧确认失效。抽检不会把 AI 分数复制成人工分数；`ai_review_summary` 单列 AI 覆盖率、评分、抽检覆盖与一致性。发现分歧或不确定标记 `calibration_required`，任何结果均不自动升级为发布验收通过。

AI 返回的证据引用会逐字验证，虚构出处/不合法 JSON 不会得到有效评分。但“文字存在”不能证明结论正确，语义支持仍由 AI 初评与人工校准判断。资料、答案和参考标注都作为不可信数据传入评审；评审可能存在偏差，参见 [LLM-as-a-Judge 原始研究](https://arxiv.org/abs/2306.05685)。

### 可选：完整人工打分

在报告每个案例的 `human_review` 填 `reviewer`、`notes`，并按固定规则给 `scores` 打 0～1 分；未评项保持 `null`。

| 字段 | 人评问题 |
|---|---|
| correctness | 结论是否正确、版本是否用对？ |
| completeness | 是否覆盖 required_points？ |
| faithfulness | 每个实质主张是否由实际给模型的资料支持？ |
| citation_support | 引用的片段是否支持对应句子？ |
| citation_coverage | 需要引用的主张是否有引用？ |
| answer_relevance | 是否解决用户的问题？ |
| uncertainty_handling | 缺失、冲突、无答案时是否如实说明？ |

可先统一采用 0=不满足、0.5=部分满足、1=满足；不适用项留空并在 notes 中说明。不把自动引文字符串匹配当成人工正确性判断。汇总已填写的评分不产生新的模型调用：

```bash
venv/bin/python scripts/evaluate_rag_quality.py \
  --review-report /tmp/rag-quality-real.json \
  --output /tmp/rag-quality-reviewed.json
```

汇总输出每项人工评分均值及已评数量。完整人工评分仍可用于校准集，不要求每题都填；先比较固定基线和候选，再按预先约定的产品目标判定。

## 5. Memory / Context 的产品验收

在已运行这轮代码的测试环境使用本人账号；动态理解的分析和消费开关仍需按原有设置启用。

测试部署需要先启用 `UNDERSTANDING_ENABLED`，再启用本人账号的分析/消费偏好。SQL 情境筛选不要求启用 Graphiti；图增强仅在 DI-2 图验收时按原有 `GRAPHITI_EPISODES_ENABLED` 和账号图偏好启用。本轮代码不会自动修改这些部署或账号开关。

| 场景 | 预期行为 |
|---|---|
| 周六下午询问当前任务 | 工作日 23 点后的规律不作为当前适用判断 |
| 周六询问下周工作日 23 点的计划 | 可以检索该规律，仍附适用条件、估计身份与反例 |
| 未来任务没有明确时段 | 标记 scope 未知，仅供参考，不补造当前时段 |
| 用户尚未设置时区 | 不把默认 UTC 当作用户当地时区来断言适用 |
| 用户纠正或忽略一条假设 | 旧判断停止进入上下文；纠正以用户自述保留 |
| 删除/修改假设的原始依据 | 后台评估尚未执行时，读取也不能沿用失效判断 |
| 出现新的反例、删除后续支持样本 | 当前推断视图立即重算支持和争议，不把保存的旧分数直接复用 |
| 旧相关记忆之前有大量新无关记忆 | 旧记忆仍有机会被相关性召回 |
| 两个账号有同主题资料和记忆 | 只返回当前账号的来源 |
| 上下文或工具结果超过预算 | 整条省略假设，不能保留结论却截掉反例 |
| Agent 中断后删除了先前查到的笔记 | 续跑重新查源，不继续引用 checkpoint 的旧原文 |

当前自然语言时间解析采用保守规则。复杂时间范围、跨时区比较及未结构化情境仍可能显示未知；这一结果优于猜测适用。派生长期记忆是 SQL 假设的可重建视图，不创建已确认事实，也没有未经校准的自动 `supported` 晋升阈值。超过 30 天无观察会提示复查，该窗口只是新鲜度提示，不证明规律错误或成立。

Memory/Hypothesis 的相关性基线仍是词法匹配，尚未把真实语义 embedding 加入这两类检索。历史回顾可以参考仍可见假设的条件与观察窗口；已撤回/替代判断不会自动重新注入，完整旧版本仍通过原有修订历史查看。

## 6. DI-2 最终验收仍单列

继续使用已有 `scripts/evaluate_dynamic_understanding.py`，按[DI-2 验收步骤](../updates/2026/2026-09-28_di2-continuous-memory-completion.md#真实验收操作)配置本人 Coach 路由及独立 Neo4j。

本轮 RAG 评测验证资料检索和回答；DI-2 还需要验证真实 Graphiti 抽取、跨会话关联、后来反例是否被找回、相较 SQL 的收益和费用。只有这些项目完成后，才更新 DI-2 的最终验收状态。长期学习效果仍属于 DI-4。

AI 初评可以减少语义质量的人评工作量，但当前新脚本只接入 RAG 回答报告，尚未自动接管 DI-2 的图抽取评测。删除/纠错生效、账号隔离、幂等、预算等由程序验证，费用读取实际 usage；学习行为改善需要真实使用记录。AI 的主观判断不能代替这些结果。
