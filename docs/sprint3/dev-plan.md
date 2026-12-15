# Sprint 3 · 开发记录｜从本地运行到失败恢复

| 任务 | 交付内容 | 检查记录 |
| --- | --- | --- |
| A1、A2 | 运行配置、执行结果和修复历史 | [状态与配置](test-reports/2026-06-23_a-acceptance.md) |
| B1、B2 | 创建虚拟环境、执行子进程、读写工作区文件 | [本机环境](test-reports/2026-06-24_b1-acceptance.md)、[文件工具](test-reports/2026-06-24_b2-acceptance.md) |
| C1～C3 | 编写代码、执行和报告 | [编码修正](test-reports/2026-06-26_c1-fix-acceptance.md)、[报告](test-reports/2026-06-25_c2-acceptance.md)、[执行](test-reports/2026-06-27_c3-acceptance.md) |
| D1 | 修复、用户决定和仅代码分支 | [主图路由](test-reports/2026-06-28_d1-acceptance.md) |
| E1～E3 | 识别中断类型，增加监控和结果页面 | [监控页](test-reports/2026-06-28_e2-acceptance.md)、[报告页](test-reports/2026-06-28_e3-acceptance.md) |
| F1～F3 | 离线集成、真实服务、缓存回归 | [测试交接](handoff-to-test-engineer.md)、[缓存结果](test-reports/2026-06-29_f3-cache-gate.md) |

## 值得保留的测试经验

一次真实规划生成了 11 步，测试却假定只调用一次运行工具，导致首次检查失败。后续修正了测试条件并复跑。应按计划中的有效步骤核对执行情况，不能用固定命令数量替代。详见 [6 月 29 日联调](test-reports/2026-06-29_f2-real-e2e-run.md)。

本轮引入的自动修复次数和当时的指标格式已经变化。涉及预算看 [Sprint 7](../sprint7/architecture.md)，涉及评级看[现行产品说明](../product-design-specification.md)。

---

[产品需求](prd.md) · [架构设计](architecture.md) · [原始测试报告](test-reports/) · [迭代索引](../sprints-1-7.md) · [当前待办](../TODO.md)
