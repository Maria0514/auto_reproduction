# Sprint 2 · 开发记录｜从仓库搜索到人工批准

| 原任务 | 主要变更 | 复查依据 |
| --- | --- | --- |
| A1～A6 | 状态与模型路由、工具循环、配置、仓库分析和早期资源渠道 | [模型路由](../../tests/test_llm_routing.py)、[Git 工具](test-reports/2026-06-01_a5-acceptance.md) |
| B1～B3、C1 | 论文信息补充、候选仓库、计划审核和恢复 | [资源搜索](test-reports/2026-06-02_b2-deep-test.md)、[审核恢复](test-reports/2026-06-03_c1-resume-e2e.md) |
| D1～D5 | 模型表单、后台执行、输入页、进度页和审核页 | [密钥回退](test-reports/2026-06-08_d1-enhance-acceptance.md)、[页面测试](test-reports/2026-06-08_d5-acceptance.md) |
| S2-12、S2-13 | 多轮讨论、确认修改和用户仓库分析 | [讨论测试](test-reports/2026-06-11_s2-12-acceptance.md)、[切换仓库](test-reports/2026-06-13_s2-13-acceptance.md) |
| E1～E3 | 单元、集成、浏览器和缓存回归 | [缓存基线](test-reports/2026-05-25_prompt-cache-baseline.md)与[同轮对照](test-reports/2026-06-02_prompt-cache-regression.md) |

## 验收结论

[6 月 13 日验收](test-reports/2026-06-13_sprint2-final-acceptance.md)时，离线测试和浏览器测试通过。当天缺少真实服务凭证，相关测试没有执行。

[6 月 14 日补测](test-reports/2026-06-14_sprint2-e2e-credential-rerun.md)记录 25 项真实链路测试通过，另外 3 项有替代覆盖。不能据此认定所有人工界面检查都已完成，也不能把旧服务的缓存命中率用作新模型的实测结果。

## 修改后容易遗漏的检查

- 讨论时切换页面，确认草稿没有被提前提交。
- 连续提交同一 URL，确认没有重复候选。模拟仓库不可用，确认计划仍可编辑。
- 使用空密钥表单并在环境中配置密钥，确认页面和已保存配置不含从环境读取的值。

---

[产品需求](prd.md) · [架构设计](architecture.md) · [原始测试报告](test-reports/) · [迭代索引](../sprints-1-7.md) · [当前待办](../TODO.md)
