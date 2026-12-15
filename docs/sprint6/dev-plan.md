# Sprint 6 · 开发记录｜修复提交、降级与任务重连

| 批次 | 修改内容 | 核查入口 |
| --- | --- | --- |
| 0 | 更改 pip 缓存目录、整理作者显示和日志类型、移除失效资源渠道 | [作者显示测试](../../tests/test_sprint6_mf2_authors.py) |
| 1 | 审核页增加数据步骤、指标步骤和资源可得性提示 | [计划检查](../../tests/test_sprint6_b1_plan_checks.py) |
| 2 | 复用降级选择，为连续缺少指标提供明确的修复建议和停止条件 | [节点测试](../../tests/test_sprint6_b2.py)、[原始输出记录](test-reports/2026-07-15_no-metrics-early-stop-payload.md) |
| 3 | 统一两类面板提交后的等待状态和自动刷新，补齐错误输出 | [监控页测试记录](test-reports/2026-07-15_batch3-execution-monitor-consolidation.md) |
| 4 | 从链接恢复任务，枚举历史任务，区分查看与重跑 | [重连与任务列表记录](test-reports/2026-07-15_batch4-reconnect-task-list.md) |
| 5 | 检查跨模块行为，使用实际服务和浏览器复查 | [7 月 16 日验证](test-reports/2026-07-16_t53-real-run-window.md) |

## 如何看待当时的结果

任务列表和带任务参数的链接经过浏览器检查。提交与降级还使用了保存的任务样本和模拟输入。当天对正常完成场景做了四次真实模型尝试，均未一次通过全部预期。各阶段有运行证据，不能据此声称同一次端到端运行已稳定通过。

[测试交接](handoff-to-test-engineer.md)列出已取消的提示词要求和仍受本机文件限制的复测。当前评级与早停类别见[技术架构](../technical-architecture.md)。

---

[产品需求](prd.md) · [架构设计](architecture.md) · [原始测试报告](test-reports/) · [迭代索引](../sprints-1-7.md) · [当前待办](../TODO.md)
