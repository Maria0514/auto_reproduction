# Sprint 1 · 测试交接｜如何区分读取失败与分析缺失

## 建议检查顺序

| 现象 | 先检查 | 原始记录 |
| --- | --- | --- |
| 查不到论文、标题或作者为空 | 检查 ID、服务返回、JSON 解析和字段回填 | [论文读取](test-reports/2026-05-14_paper-intake-e2e.md) |
| 方法概要只有摘要，数据集或指标缺失 | 对照章节标题、实际读取的章节及降级说明。论文没报告的数字应保持缺失 | [论文分析](test-reports/2026-05-15_paper-analysis-e2e.md) |
| 分析完成却不能恢复 | 核对任务标识、数据库路径和后续节点实际收到的状态 | [主图联调](test-reports/2026-05-17_graph-d1-e2e.md) |

## 如何复查

离线先检查 [基础导入](../../tests/test_sprint1_smoke.py)、[主图](../../tests/test_graph.py)和 [DeepXiv 错误映射](../../tests/test_deepxiv_error_mapping.py)。真实论文请求另行确认额度。记录论文 ID、使用的模型、章节和缺失项，不在报告中附上密钥。

[最终验收](test-reports/2026-05-17_sprint1-final-acceptance.md)当时通过。报告中关于后续节点尚未实现的限制已经解除。缓存命中率取决于服务是否返回统计，跨服务对比仍需独立实验。

---

[产品需求](prd.md) · [架构设计](architecture.md) · [开发记录](dev-plan.md) · [原始测试报告](test-reports/) · [迭代索引](../sprints-1-7.md) · [当前待办](../TODO.md)
