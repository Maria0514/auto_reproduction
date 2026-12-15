# Sprint 4 · 开发记录｜在原流程中接入工具与凭证

| 任务 | 本轮改动 | 复查入口 |
| --- | --- | --- |
| A1～A3 | 增加凭证存储、所需状态和配置 | [存储与环境变量](test-reports/2026-07-02_a3-d2-acceptance.md) |
| B1、B2 | 请求用户输入，验证中断时的重放范围 | [输入工具](test-reports/2026-07-03_b1-acceptance.md)、[重放测试](../../tests/test_sprint4_b2_interrupt3_idempotency.py) |
| C1、C2 | 编码节点接入短命令自检和提问 | [编码与执行联调](test-reports/2026-07-04_cef-acceptance.md) |
| D1、D2 | 依赖安装和命令运行传入外部环境，过滤不必要的变量 | [环境隔离测试](../../tests/test_sandbox_env_isolation.py) |
| E1～E4 | 将环境准备和实验命令做成工具，合并执行结果并检查旧流程 | [执行测试](test-reports/2026-07-04_e3-e4-acceptance.md)、[回归补充](test-reports/2026-07-05_le401-regression-backfill.md) |
| F1 | 监控页显示问题、输入框和记住选项 | [交互测试](../../tests/test_sprint4_f1.py) |
| G1～G3 | 覆盖检查、真实服务和缓存对照 | [测试交接](handoff-to-test-engineer.md) |

## 取舍与后续变化

沿用七个节点，编码负责改文件，执行负责运行。缺少参数时在原地提问，避免为每一种凭证新增节点。Sprint 5 将部分凭证需求提前到计划，Sprint 6 让用户的降级决定贯穿后续步骤。排查重复提问时要同时看这三轮设计。

---

[产品需求](prd.md) · [架构设计](architecture.md) · [原始测试报告](test-reports/) · [迭代索引](../sprints-1-7.md) · [当前待办](../TODO.md)
