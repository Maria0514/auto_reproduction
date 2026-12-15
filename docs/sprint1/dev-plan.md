# Sprint 1 · 开发记录｜先验证输入，再验证分析结果

| 原任务 | 交付物 | 发生问题先查哪里 |
| --- | --- | --- |
| A1～A4 | 依赖、配置、全局状态、通用异常 | [配置](../../config.py)和[错误分类](../../core/errors.py) |
| B1～B4 | SQLite 保存、模型客户端、DeepXiv 工具、节点内工具循环 | [模型测试](../../tests/test_llm_client.py)和[工具循环测试](../../tests/test_react_base.py) |
| C1、C2 | 读取论文并从章节提取实验信息 | [读取测试](../../tests/test_paper_intake.py)和[分析测试](../../tests/test_paper_analysis.py) |
| D1 | 连接节点，验证顺序与状态传递 | [主图单元测试记录](test-reports/2026-05-17_graph-d1-unit.md) |
| E1～F2 | 检查导入、修正缺失字段、验收与交接 | [测试交接](handoff-to-test-engineer.md) |

## 当时解决的问题

读取工具的输出曾使用 Python 字典的字符串表示。模型可以继续回答，但程序无法按 JSON 回填字段。排查这类问题时，要同时检查工具原始响应、解析后的字段和最终状态。

[5 月 17 日验收](test-reports/2026-05-17_sprint1-final-acceptance.md)记录了 AC-1 到 AC-9 的覆盖情况。后续迭代已更换模型配置形式和依赖版本。重建环境请用[当前安装说明](../../README.md)。

---

[产品需求](prd.md) · [架构设计](architecture.md) · [原始测试报告](test-reports/) · [迭代索引](../sprints-1-7.md) · [当前待办](../TODO.md)
