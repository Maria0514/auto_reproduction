# 平台相关测试清单

在 `511ce2c` 上按 `platform_limit` 收集到 **14 项**。标记只表示日常回归把它们单独处理。没有执行就不能记为通过，环境不同也不保证一定失败。

## 1. 如何复查

在仓库根目录运行。第一条只列名称，第二条在具备相应条件的测试环境中执行。

```powershell
.\.venv\Scripts\python.exe -m pytest --collect-only -q -m "platform_limit" tests
.\.venv\Scripts\python.exe -m pytest -q -m "platform_limit and not e2e and not browser" tests
```

[pytest.ini](../../pytest.ini) 默认排除 `e2e` 和 `platform_limit`。显式指定 `-m` 时用新的标记表达式。应保留用例名称、参数、系统、Python 和依赖版本、失败位置和异常类型，区分环境准备失败与断言失败。

## 3. 当前 14 项

| 类别 | 测试文件和函数 | 数量 | 要核对的条件 |
| --- | --- | --- | --- |
| P1 符号链接 | [文件工具测试](../../tests/test_sprint3_b2_strengthen.py)中的 `test_symlink_escape_write_rejected`、`test_symlink_escape_read_rejected`、`test_symlink_escape_list_rejected` | 3 | 先确认测试目录能创建符号链接。建链失败时未验证读写或列目录的边界 |
| P2 文件权限 | [凭证测试](../../tests/test_sprint4_a3.py)中的 `test_cp_a3_1_file_permission_is_0600`、`test_cp_a3_4_git_credential_generates_askpass_script`、`test_hardening_remember_relocks_preexisting_loose_permissions` | 3 | 验证凭证文件和辅助脚本的权限，以及覆盖旧文件时重新限制权限 |
| P2 文件权限 | [交互测试](../../tests/test_sprint4_e2e.py)中的 `test_cp_g2_2_mask_engaged_and_bydesign_stores`、`test_cp_g2_3_credential_env_reaches_subprocess_via_spy` | 2 | 核对保存的文件权限。Windows 的权限模型与 POSIX 不同，不能根据这些用例推断 Windows 已提供同等保护 |
| P3 脚本执行 | [凭证测试](../../tests/test_sprint4_a3.py)中的 `test_cp_a3_4_askpass_script_echoes_token` 和 `test_hardening_askpass_host_sanitized_no_path_escape` 的三个参数 | 4 | 用例直接运行 `/bin/sh`。检查该解释器能否启动，不能只检查是否安装 Git |
| P5 检查点 | [恢复中断](../../tests/test_e2e2_acceptance_gaps.py)的 `test_e2e2_acc_crash_after_resume_consumed_is_judged_awaiting_not_no_report` 和[连续提问](../../tests/test_sprint5_t22_coding_gate.py)的 `test_e2e2_second_serial_interrupt_snapshot_shape_and_controller_judgement` | 2 | 对照依赖版本检查 `snapshot.next`、已写入的恢复信息和控制器的状态判断 |

P2 共 5 项，涉及产品在 Windows 上的实际保护能力。P5 涉及恢复语义，需要检查当前依赖与程序是否匹配。两类问题都不能简单归入“机器配置不同”。

## 6-B. 缺少数据库样本

[Sprint 6 任务状态测试](../../tests/test_sprint6_s6_07_task_status.py)另有两项需要 `tests/fixtures/checkpoints_s6_full20.db`。缺文件、空库或不可读时会跳过，不在上述 14 项内。有可用副本后再复测。

## 7. 如何维护

原批次 2 的核对项为 CP-2.12-1。新失败先查代码和测试，不直接加入清单。若要认定为原有平台问题，按原约定在基准 `ac60379` 对照运行，记录命令、失败位置和异常。移除标记前确认默认环境能稳定执行原断言。更新清单时按实际收集结果逐项核对，参数化用例分别计数。

## 9. 历史数量为什么不同

最初登记 53 项。处理路径分词、测试路径、环境变量和缺失样本后剩 22 项。2026 年 11 月 14 日又有 8 项回到默认回归，剩下 14 项。

这 8 项用模拟虚拟环境启动 Python。旧测试依赖符号链接，且缺少 `pyvenv.cfg`。改为复制启动程序并写入配置后，无需建链也能执行。另有 3 项专门测试符号链接，不能用复制文件替代。原环境在允许建链时这 3 项通过，仍保留平台标记。

---

[需求与验收](prd.md) · [技术设计](architecture.md) · [开发计划](dev-plan.md) · [交接与测试](handoff.md) · [产品决策](global-prd-review.md) · [当前待办](../TODO.md)
