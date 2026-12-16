# Sprint 8 交接与测试

**2026 年 12 月 16 日**　批次 8 已接通规划审核、独立提取、只读评测、补评和报告。先看[验证记录](test-reports/2026-12-16-sp8-implementation.md)和[待办](../TODO.md)。12 月 8 日的原始状态缺失，历史重放待验。

**逐步续跑。** 12 月 16 日 `1301.3342` 试跑的一条正式实验命令共成功执行 4 次。首次依赖探测失败触发修复，后两轮提取自检影响了实验指纹，三次复用检查都将 `json.load` 当作缺失文件。按[逐步续跑改造](dev-plan.md#逐步续跑改造)复查。[续跑测试](../../tests/test_sprint8_step_reuse.py)和[评测流程测试](../../tests/test_sprint8_assessment_flow.py)已覆盖新版离线场景。用旧论文的脚本和临时副本复查，7 份中间文件及自检脚本没有影响实验指纹，改动间接导入的模块会使指纹变化。实际模型的续跑选择仍待验证。下表批次 6 记录保留原口径。

## 1. 如何复查

环境、依赖和启动方式见 [README](../../README.md)。在仓库根目录使用项目虚拟环境。下列命令分别运行常规离线回归、列出平台相关测试、对 `core` 做独立类型检查。

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m pytest -q -m "not e2e and not browser and not platform_limit"
.\.venv\Scripts\python.exe -m pytest -q --collect-only -m "platform_limit" tests
.\.venv\Scripts\python.exe -m mypy --no-incremental --cache-dir=nul
```

显式指定 `-m` 时要写全排除条件。默认配置仍包含浏览器测试。真实论文测试会使用服务配额，须先确认论文、调用范围与费用。不要把未经脱敏的配置、数据库、日志或任务状态放进仓库。

复测文件读写时给每个用例分配独立临时目录，避免上一次的残留文件改变结果。过去两个用例受同一文件影响，见[测试隔离复查](test-reports/2026-08-07_p-s8-20-isolation-fix.md)。

## 2. 验证结果对应哪个版本

| 日期 | 范围 | 结果与限制 |
| --- | --- | --- |
| 12 月 6 日 | 批次 7 常规离线回归 | 两次均为 2715 通过、30 跳过、72 未选、7 项预期失败、0 失败。类型检查曾报 `core/graph.py` 重载错误 P-S8-69 |
| 12 月 15 日 | `511ce2c` 的文档核对，Python 3.13.18 | 两组选测共 454 项通过。另收集到 14 项平台测试，未执行。mypy 2.4.1 按 [mypy.ini](../../mypy.ini) 的 Python 3.11 目标检查 28 个源文件，未复现 P-S8-69。没有据此认定旧环境的问题已修复 |
| 12 月 16 日 | [批次 8 离线回归](test-reports/2026-12-16-sp8-implementation.md) | 2764 通过，0 失败，31 跳过，72 未选，7 项预期失败。mypy 检查 32 个源文件通过。待做历史原件重放与浏览器验证 |

12 月 15 日的选测包含全部 8 个 `test_sprint8_*.py` 文件，以及提示词、计划提醒、步骤核对、结果数据、报告、界面用语和审核数据相关测试。没有重跑完整回归、浏览器或在线实验。另用构造数据验证了两处现象，五项目标无法核实时仍可判成功，明确返回空列表时会错误显示旧版本提示。

## 3. 验收编号与证据入口

每条要求的完整含义见[需求第 5 节](prd.md)。本表用于定位实现或证据。测试能覆盖的范围与真实运行结论分开记录。

| 验收项 | 证据入口 | 复核重点 |
| --- | --- | --- |
| AC-S8-01 至 AC-S8-05 | [规划提示](../../tests/test_sprint5_t15_planning_prompt.py) · [编码提示](../../tests/test_sprint8_s8_1a3_coding_prompt_guard.py) · [执行提示](../../tests/test_sprint5_t14_execution_prompt.py) | 交付物、成功标准、读文件和旧指标移除 |
| AC-S8-06 至 AC-S8-09 | [执行约束](../../tests/test_sprint8_exec_contract.py) · [论文原值复查](test-reports/2026-08-12_ar14-chain-review.md) · [证据测试](../../tests/test_sprint8_b7_evidence_shape.py) | 逐项检查来源和数值，保留三条评级限制。给模型不同标准后，仍要核对它如何使用标准 |
| AC-S8-10 至 AC-S8-12 | [四档对照用例](../../tests/test_sprint8_ac10_11_conclusion_levels.py) · [定性证据](../../tests/test_sprint8_b7_evidence_shape.py) | 部分复现、无对照组的单组结果、无数值的定性文件 |
| AC-S8-13、AC-S8-14 | [W6 测试](../../tests/test_sprint8_s811_w6_criteria_guard.py) · [审核页](../../ui/pages/plan_review.py) | 标准只读展示。仍需浏览器复查 W6 出现后能否批准 |
| AC-S8-15 至 AC-S8-18 | [执行节点](../../core/nodes/execution.py) · [审计展示](../../tests/test_sprint5_t32_reporting_audit.py) | 论文基准、三态核验、审计用途、后续路由与早停 |
| AC-S8-19、AC-S8-20、DA-S8-1 | [报告渲染](../../tests/test_sprint5_t34_report_render.py) · [用户文案](../../tests/test_s708_user_text_guard.py) | 保留数据维度。异常分组或单元格不能把程序对象原样展示给用户 |
| AC-S8-21 至 AC-S8-23 | [测试基准](dev-plan.md)及下文五项决策 | 源码和提示词变更有依据，比较用例数时保留筛选条件。原始增减记录在旧开发计划第 8 节 |
| AC-S8-24、AC-S8-25 | 第 5 节的真实运行记录 | 11 月 28 日验证了报告生成和具体成功标准。逐项目标是否有可靠证据仍要复查 |
| AC-S8-26 | [新旧状态兼容测试](../../tests/test_sprint5_t26_grouped_metrics.py) | 旧执行结果字段不再生产或消费，旧记录仍能读取 |
| AC-S8-27 至 AC-S8-31 | [单步预算](test-reports/2026-11-21_t-s8-6-6-w7-budget.md) · [复用检查](test-reports/2026-11-21_t-s8-6-4-ledger.md) · [完成数](test-reports/2026-11-21_t-s8-6-5-m3.md) · [披露](test-reports/2026-11-21_t-s8-6-7-disclose.md) | 批次 6 已交付。部分检查使用未入库的临时脚本 |
| AC-S8-32 至 AC-S8-34 | [等待超时](test-reports/2026-11-21_t-s8-6-2-panea-watchdog.md) · [页面恢复](test-reports/2026-11-21_t-s8-6-3-paneb-copy.md) · [验收](test-reports/2026-11-21_t-s8-6-8-closeout.md) | 验证超时后有状态、有出口、有记录。仍需排查卡住原因 |
| AC-S8-35 | [字段核验](../../tests/test_sprint8_b7_evidence_shape.py) · [失败原因和旧任务](../../tests/test_sprint8_b7_reason_and_literal.py) | 批次 7 已交付。复测时把缺字段、值不符、格式不支持分开 |
| AC-S8-36 | [批次 8 验收用例](dev-plan.md) | 已验证构造数据的目标计数、反例与补评。原始案例 ① 待验 |

### W6 的四个容易混淆的检查

| 编号 | 具体测试 | 预期 |
| --- | --- | --- |
| G8 | `test_g8_paper_reported_baseline_reaches_check_plan` | 论文基准名经真实摘要进入候选项。成功标准引用该名称时不提醒 |
| G9 | `test_g9_vague_criteria_warns_when_only_baseline_present` | 只有论文基准时，空泛标准仍触发提醒。移除摘要中的基准后此测试应失败 |
| G10 | [外层数据检查](../../tests/test_sprint7_s708_payload_probe.py)及[审核中断测试](../../tests/test_sprint4_e2e.py) | 外层恰有 11 个键 |
| G11 | `test_production_digest_key_set_is_exact` | 内层摘要恰有方法、数据集、指标、框架和 `baseline_results` 五个键，无原值时保留空字典 |

G8、G9、G11 位于 [W6 测试文件](../../tests/test_sprint8_s811_w6_criteria_guard.py)。旧注释也把内层称为 G10，查找时以函数名为准。

## 4. AC-S8-22 的五项决策

1. 模型可以提出评级，程序逐条核验它引用的证据。原规则 R-S4-01 已撤销。
2. S7-13 依赖模型自行约束的做法已停用。程序按来源分别检查产物和论文原值。
3. 允许删除原先要求保留的 `_apply_no_metrics`，仍保留读取旧记录需要的 `NO_METRICS` 枚举。
4. 撤销原方案中的“配套 2”。代码审计结果交给执行模型参考，并在报告中展示。审计命中本身不再自动降低评级。
5. 取消 A-S8-02 中不增加计划字段的限制。计划新增 `success_criteria`，写明这篇论文的成功标准。

`check_plan` 为 W6 增加了有默认值的关键字参数，原调用仍兼容。W7 复用计划数据，没有再加参数。执行模型提出的结论必须有可核验依据，审计与 W6 都不能保证结果真实或门槛合理。跨版本统计成功率前要分开评级规则、计划标准和运行范围。

## 5. 真实运行记录

| 时间 | 观察到什么 | 能得出什么结论 |
| --- | --- | --- |
| [11 月 18 日](test-reports/2026-11-18_t-s8-5-1-realrun-attempt.md) | 产生了部分文件，最终判失败，没有报告 | AC-S8-24 未达到。暴露单步超时、重复执行和步骤漏计问题 |
| [11 月 27 日](test-reports/2026-11-27_t-s8-5-1-realrun-retry.md) | 重试仍未完成完整流程 | 不能据此验收最终报告 |
| [11 月 28 日](test-reports/2026-11-28_t-s8-5-1-realrun-success.md) | 完整生成报告，评级为「仅代码跑通」。标准引用 1-NN 错误率等指标 | 当时记录 AC-S8-25 达到，AC-S8-24 按当时要求记为“字面达成”。事后确认数值打包、派生值等影响了核验，不能据此证明逐条结论可信 |
| 12 月 7 日 | `write_code_file` 连续缺少参数。错误已返回模型，但它仍重复提交 | D-S8-08 需要处理重复无效调用，不能简单归因于缺失错误反馈 |
| 12 月 8 日 | 23 条证据仅 E23 通过，17 条找不到字段。5 项预期均无法核实，评级却是「复现成功」 | 字段定位失败与评级不一致需分别验证。前者仍要对照原始文件检查 |

12 月两次运行可查 `git show 511ce2c:docs/TODO.md` 的历史记录。旧文档章节与行号可用同一提交查阅。保留原始报告，后续复测要另存结果，避免把不同次运行的文件混用。

---

[需求与验收](prd.md) · [技术设计](architecture.md) · [开发计划](dev-plan.md) · [产品决策](global-prd-review.md) · [平台测试](platform-red-whitelist.md) · [当前待办](../TODO.md)
