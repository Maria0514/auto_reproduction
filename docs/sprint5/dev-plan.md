# Sprint 5 · 开发记录｜从 EvoSkills 的错误结论追到各个环节

[原始反馈](manual-run-feedback.md)列出 11 个问题。下表保留修改位置和验证入口，方便沿着同一案例排查。

| 批次 | 工作内容 | 代表性测试 |
| --- | --- | --- |
| 0 | 检查事件能否传到前台。修正批准后页面去向和结束判定 | [页面路由](../../tests/test_sprint5_s5_08_routing.py) |
| 1 | 配置和状态字段，编码、执行与规划的提示要求 | [规划提示](../../tests/test_sprint5_t15_planning_prompt.py) |
| 2 | 在编码前检查凭证，记录降级，核对执行步骤，调整可用轮次 | [凭证检查](../../tests/test_sprint5_t22_coding_gate.py)、[步骤核对](../../tests/test_sprint5_t24_reconcile.py) |
| 3 | 检查生成代码，展示逐项目标、评级、产物路径和可疑内容 | [代码审计](../../tests/test_sprint5_t31_honesty_audit.py)、[结果呈现](../../tests/test_sprint5_t34_report_render.py) |
| 4 | 连接模型回调、应用控制器与监控页 | [事件采集](../../tests/test_sprint5_t41_activity_stream.py)、[页面展示](../../tests/test_sprint5_t43_activity_render.py) |
| 5 | 使用固定样本检查需求覆盖，安排在线验证 | [验收对照](test-reports/2026-07-09_t52-ac-matrix-audit.md)、[真实服务记录](test-reports/2026-07-09_t53-real-run-window.md) |

## 自动化通过后还发现了什么

[7 月 12 日浏览器走查](test-reports/2026-07-12_master-browser-walkthrough-blockers.md)发现，批准计划并选择降级后，页面可能一直停在提交前的状态。后台是否已经收到回答与前台是否重新显示进度，是两个需要分别验证的问题。[Sprint 6](../sprint6/prd.md)因此补充提交后的过渡状态、任务重连和降级记录。

活动记录是否能持续滚动、真实产物路径能否查找和复制仍需按[测试交接](handoff-to-test-engineer.md)复查。

---

[产品需求](prd.md) · [架构设计](architecture.md) · [原始测试报告](test-reports/) · [迭代索引](../sprints-1-7.md) · [当前待办](../TODO.md)
