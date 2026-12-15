# Sprint 1～7 文档索引

从这里查一项功能为何这样设计、当时怎样验收，以及哪些结论后来有了变化。安装和运行见 [README](../README.md)，当前行为见[产品说明](product-design-specification.md)和[技术架构](technical-architecture.md)，尚未解决的问题见[待办](TODO.md)。

## 按问题查找

点击问题查看当时的需求。开发记录列出实现、原始测试报告和遗留问题。验收编号按主题归并，Sprint 5、6 的编号表在测试交接中，其他各轮在需求文档中。

| 迭代 | 当时要解决的问题 | 设计与实现 | 补充材料 |
| --- | --- | --- | --- |
| 1 | [输入论文编号后，怎样读取和分析论文？](sprint1/prd.md) | [架构](sprint1/architecture.md) · [开发记录](sprint1/dev-plan.md) | [测试交接](sprint1/handoff-to-test-engineer.md) |
| 2 | [怎样选参考仓库、修改计划并批准编码？](sprint2/prd.md) | [架构](sprint2/architecture.md) · [开发记录](sprint2/dev-plan.md) | [界面设计](sprint2/ui-optimization-plan.md) · [页面原型](sprint2/ui-mockup/index.html) |
| 3 | [代码运行失败后，何时自动修复，何时请用户决定？](sprint3/prd.md) | [架构](sprint3/architecture.md) · [开发记录](sprint3/dev-plan.md) | [跨轮保留的状态](sprint3/dev-loop-compatibility-matrix.md) · [测试交接](sprint3/handoff-to-test-engineer.md) |
| 4 | [运行中缺少参数或凭证时，怎样暂停并继续？](sprint4/prd.md) | [架构](sprint4/architecture.md) · [开发记录](sprint4/dev-plan.md) | [测试交接](sprint4/handoff-to-test-engineer.md) |
| 5 | [脚本运行成功，报告为什么仍可能有误？](sprint5/prd.md) | [架构](sprint5/architecture.md) · [开发记录](sprint5/dev-plan.md) | [手动运行原始反馈](sprint5/manual-run-feedback.md) · [产品决策](sprint5/global-prd-review.md) · [测试交接](sprint5/handoff-to-test-engineer.md) |
| 6 | [提交决定或关闭页面后，怎样找回原任务？](sprint6/prd.md) | [架构](sprint6/architecture.md) · [开发记录](sprint6/dev-plan.md) | [产品决策](sprint6/global-prd-review.md) · [测试交接](sprint6/handoff-to-test-engineer.md) |
| 7 | [计划能否在本机执行，实验有没有按计划做完？](sprint7/prd.md) | [架构](sprint7/architecture.md) · [开发记录](sprint7/dev-plan.md) | [产品决策与旧编号对照](sprint7/global-prd-review.md) |

## 读旧报告时容易弄混的事

- **计划批准和失败重试。** 批准计划只决定能否开始编码。执行失败后是否自动重试，还要看错误原因和剩余预算。当前默认值见 [config.py](../config.py)。
- **完成步骤和覆盖实验。** [S7-11 的 UMAP 实验](sprint7/test-reports/2026-08-02_s711-real-run.md)完成了 12 步，但脚本跳过了 COIL-20。[S7-13 的实验](sprint7/test-reports/2026-08-02_s713-real-run.md)把不同数据集的同名指标合并，导致 24 个值只留下 8 个。解读那次结果时请看[后续复核](sprint7/test-reports/2026-08-03_s713-independent-acceptance.md)。
- **历史评级和当前评级。** 旧报告沿用当时的术语和证据要求。比较两次运行前，先核对实验范围、原始产物和评级规则。当前仍有目标全部无法核实却判为成功的问题，详见[修复计划](TODO.md)。

## 按原验收条款复查

各轮摘要便于定位问题。复测旧版本时，还要对照当时的输入、预期输出和失败条件。以下链接固定到整理前的提交 `511ce2c`。历史预算、评级名称和已撤销的要求只适用于对应版本。

| 迭代 | 验收原文 | 复测时容易漏掉的条件 |
| --- | --- | --- |
| 1 | [AC-1～9](https://github.com/Maria0514/auto_reproduction/blob/511ce2ca64190958963d0384705add94c85fbf03/docs/sprint1/prd.md?plain=1#L706-L755) | 检查论文与分析字段，并用新建的图实例和相同任务标识读回状态 |
| 2 | [AC-S2-01～26](https://github.com/Maria0514/auto_reproduction/blob/511ce2ca64190958963d0384705add94c85fbf03/docs/sprint2/prd.md?plain=1#L714-L826) | 区分讨论和修改计划。确认后只重生成一次，失败时仍能手动提交意见 |
| 3 | [AC-S3-01～10](https://github.com/Maria0514/auto_reproduction/blob/511ce2ca64190958963d0384705add94c85fbf03/docs/sprint3/prd.md?plain=1#L507-L545) | 修复按整轮计数。重放不重复扣预算，仅生成代码时跳过实验与修复 |
| 4 | [AC-S4-01～14](https://github.com/Maria0514/auto_reproduction/blob/511ce2ca64190958963d0384705add94c85fbf03/docs/sprint4/prd.md?plain=1#L342-L355) | 中断前的工具不能重复写文件或运行命令。敏感值须逐处检查 |
| 5 | [AC-S5-01～21](https://github.com/Maria0514/auto_reproduction/blob/511ce2ca64190958963d0384705add94c85fbf03/docs/sprint5/prd.md?plain=1#L222-L242) | 审计既要检出已知问题，也要用干净样本查误报。活动记录不能代替步骤证据 |
| 6 | [AC-S6-01～23](https://github.com/Maria0514/auto_reproduction/blob/511ce2ca64190958963d0384705add94c85fbf03/docs/sprint6/prd.md?plain=1#L208-L230) | 同一问题不能重复提交，下一次提问仍须能回答。重连不可自动推进中断任务 |
| 7 | [01～08](https://github.com/Maria0514/auto_reproduction/blob/511ce2ca64190958963d0384705add94c85fbf03/docs/sprint7/prd.md?plain=1#L320-L327) · [09～14](https://github.com/Maria0514/auto_reproduction/blob/511ce2ca64190958963d0384705add94c85fbf03/docs/sprint7/architecture.md?plain=1#L569-L574) · [15～26](https://github.com/Maria0514/auto_reproduction/blob/511ce2ca64190958963d0384705add94c85fbf03/docs/sprint7/prd.md?plain=1#L328-L339) · [27～31](https://github.com/Maria0514/auto_reproduction/blob/511ce2ca64190958963d0384705add94c85fbf03/docs/sprint7/prd.md?plain=1#L508-L512) · [32～43](https://github.com/Maria0514/auto_reproduction/blob/511ce2ca64190958963d0384705add94c85fbf03/docs/sprint7/prd.md?plain=1#L688-L699) · [44～55](https://github.com/Maria0514/auto_reproduction/blob/511ce2ca64190958963d0384705add94c85fbf03/docs/sprint7/prd.md?plain=1#L1000-L1011) | 09～14 在架构文档中。区分计划提醒、工具拒绝、真正执行和产物来源 |

## 查原文和旧行号

原始测试报告、手动反馈和样本保留原样。旧报告里的章节和行号可能指向更早的版本。在项目根目录可用第一条命令查看整理前的开发计划，用第二条按验收编号查原文。若报告注明了特定提交，可把 `511ce2c` 换成该提交号。

```powershell
git show 511ce2c:docs/sprint7/dev-plan.md
git grep -n -F AC-S7-41 511ce2c -- docs/sprint7/prd.md
```

例如，旧版 Sprint 7 开发计划第 15～22 节讲修复历史，23～31 节讲环境探测，32～40 节讲计划调整。第 41～48 节核对代码目录，49～56 节核对步骤，57～59 节讲命令解析，60～63 节讲多组指标。
