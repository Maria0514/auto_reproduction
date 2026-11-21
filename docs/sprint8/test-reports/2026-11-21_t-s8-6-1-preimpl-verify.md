# `T-S8-6-1` 实现前核实 + 面 B「现码必红」取证（零生产改动）

> **任务**：`docs/sprint8/dev-plan.md` **v1.4** §9A `T-S8-6-1`（`dev-plan:3321-3345`）
> **验收对象**：`AC-S8-33` ①-a / ①-b / ①' 的**改前基线**（`prd.md` v5.2 §5）+ `AC-S8-32`（两档前提）
> **执行人**：全栈开发代理　**日期**：2026-11-21　**基线 HEAD**：`478adee`（`docs(s8): 批次 5 真跑暴露的三条 P0 归口为需求变更 …`）
> **环境**：`D:\study\auto_reproduction\.venv\Scripts\python.exe` = Python **3.11.9** / streamlit **1.58.0** / langgraph **1.2.16**
> **零生产改动**：取证期间（三个探针跑完后现查）`git status --porcelain` **全空**、`git diff -- app.py core ui sandbox config.py tests` **全空**（探针落 `workspace/`，`.gitignore:11` 已忽略 `workspace/`）；本任务**唯一**的落盘是本文 + `dev-plan` 里 `T-S8-6-1` 的 6 条 CP 勾选（见 §1 与文末附录 B）

---

## §0 一句话结论

🔴 **「现码必红」成立**：真实阻塞线程 + `next=('planning',)` + `interrupts=0` 的构造，现码判 **`running`**
（`AC-S8-33①-a` 换发后要求的 `interrupted` 不成立）⇒ **改前红有证据**；同一构造下监控页走 **case⑦**
（标题「论文自动复现 — 执行监控」、**零按钮**），`btn_orphan_resume` **不存在**。
①-b 现码 `running`（绿，改后必须仍绿）、①' 现码 `awaiting`（绿），两条守门基线均与文档一致。
**`T-S8-6-2` 的实现前提成立**（`has_active_worker` 现签名只有 `thread_id` 一个参数，四个调用点齐备，两处并发闸可直接改）。

---

## §1 执行命令与零改动自证

探针脚本（**不进版本库测试目录**，`workspace/` 已被 `.gitignore` 忽略）：

| 脚本 | 覆盖 | 命令 | 退出码 |
|---|---|---|---|
| `workspace/_s8_b6_probe/probe_static.py` | 落点行号 / 优先级逐字 / prompt 旧哈希 / AST 字面量 | `.venv\Scripts\python.exe workspace\_s8_b6_probe\probe_static.py` | **0** |
| `workspace/_s8_b6_probe/probe_ac_s8_33_derive.py` | ①-a / ①-b / ①' 三条状态基线 | `… \probe_ac_s8_33_derive.py` | **0** |
| `workspace/_s8_b6_probe/probe_ac_s8_33_ui.py` | ①-a 的**界面面**（真实 `render()`） | `… \probe_ac_s8_33_ui.py` | **0** |

（三条命令均带 `PYTHONUTF8=1`；stdout/stderr 分别落 `workspace/_s8_b6_probe/out_*.txt` / `err_*.txt`。
stderr 只有两条非致命告警：streamlit `missing ScriptRunContext` 与「非 POSIX 平台无法强制 checkpoint DB 0600 权限」。）

**零生产改动自证**（2026-11-21 16:06–16:09 三个探针跑完后现查）：

```
$ git status --porcelain
（空输出）
$ git diff --stat -- app.py core ui sandbox config.py tests
（空输出）
$ git check-ignore -v workspace/_s8_b6_probe/probe_static.py
.gitignore:11:workspace/	workspace/_s8_b6_probe/probe_static.py
```

> 令牌面：`whoami /priv` 仍只有 `SeChangeNotifyPrivilege` 一条（`MEMORY` §一）。本任务的探针**只用线程与进程内对象**
> （`threading.Event().wait()` + `langgraph.types.StateSnapshot` + `streamlit.testing.v1.AppTest`），**不依赖真子进程、不依赖符号链接**
> ⇒ 受限令牌**未造成任何一步跑不了**。行号与输出一律以本机磁盘为准。

---

## §2 `CP-6.1-1`：`app.py` 五组落点 + 优先级顺序 + R7 三条件（逐字）

### 2.1 五组落点（全部 2026-11-21 **现查**，不引用计划）

| 组 | 落点 | 现查行号 | 备注 |
|---|---|---|---|
| ① 三张进程内映射 | `_WORKER_STARTED_AT` / `_WORKER_ABANDONED` / `_WORKER_RETRIES` | **0 命中（现码不存在）** | 现存在的是 `_THREAD_WORKERS`（`app.py:139`）+ `_THREAD_WORKERS_LOCK`（`app.py:140`）；`_WORKER_STALL_TIMEOUT_S` / `_WORKER_STALL_TIMEOUT_EXECUTION_S` 同样 **0 命中** |
| ② `has_active_worker` | `app.py:515-524`（`def` 在 `:515`，判据在 `:524`） | **515-524** | 签名 `(self, thread_id: str) -> bool` ⇒ **只有一个业务参数** |
| ③ `derive_task_status` | `app.py:178-212`（`def` `:178`） | **178-212** | 纯函数；R1..R7 见下 |
| ④ 两处并发闸（临界区） | `resume_with`：`with _THREAD_WORKERS_LOCK` = **`app.py:354-362`**；`resume_task`：**`app.py:626-632`** | **354-362 / 626-632** | 两处都在临界区内直接 `existing.is_alive()` 判定，**均未调用 `has_active_worker`** ⇒ 与架构 §19.6 裁定 3 的"临界区内不得调 `has_active_worker`"现码已兼容 |
| ⑤ 四个状态推导调用点 | `get_task_status` **`app.py:558`**；`list_threads` **`app.py:594-595`**；监控页 case⑤a **`ui/pages/execution_monitor.py:979`**；监控页 case⑥ter **`ui/pages/execution_monitor.py:1027`** | **4 处，别处零命中** | 全仓（`app.py` + `core/` + `ui/` + `sandbox/`，共 50 个 py 文件、排除 `tests/` 与 `.venv/`）grep 收网：`has_active_worker(` / `derive_task_status(` 的**调用**只有这 4 处 |

**"三张映射该加在哪"（给 `T-S8-6-2` 的落点建议，本任务不动）**：
模块级紧邻 `app.py:139-140`（`_THREAD_WORKERS` + 同一把 `_THREAD_WORKERS_LOCK` 之后）；写入点 =
`_register_worker`（`app.py:143-146`，记 `started_at`）、`resume_with` 临界区 `app.py:362` 与 `resume_task` 临界区 `app.py:632`
（两处都在 `_THREAD_WORKERS[thread_id] = thread` 同一临界区内补 `started_at`）、`_unregister_worker`（`app.py:149-156`，同批清理）、
`_reset_for_tests`（**`app.py:159-162`，同批清空三张新映射**——否则跨用例泄漏，见 §9 提示 1）。

### 2.2 优先级注释逐字（`app.py:181`）

```
    优先级 ``R1>R2>R3>R5>R4>R6>R7``（[BUG-E2E2-03] R5 已上移到 R4 之前）。
```

与 `dev-plan` / 架构 §18.4 第 5 条记载的 `R1>R2>R3>R5>R4>R6>R7` **逐字一致**。

### 2.3 R7 三条件逐字（`app.py:204-212`，含 R5/R6 上下文）

```python
    if GraphController._has_interrupt(snapshot):
        return TASK_STATUS_AWAITING  # R5
    next_ = getattr(snapshot, "next", None) or ()
    if not next_:
        # R4a/R4b：图已到 END（且无挂起 interrupt）
        return TASK_STATUS_DONE if values.get("report_path") else TASK_STATUS_NO_REPORT
    if has_active_worker:
        return TASK_STATUS_RUNNING  # R6
    return TASK_STATUS_INTERRUPTED  # R7
```

即 R7 = **`next_` 非空 ∧ 无 interrupt（`_has_interrupt` 假，`app.py:204`）∧ `has_active_worker` 假（`app.py:210` 不成立）**。
R5 在 R6/R7 之前且**不看 `next`** ⇒ "有 interrupt 的等待输入"在结构上掉不进 R7（`R-S8-33` 记载成立）。

### 2.4 `has_active_worker` 判据逐字（`app.py:522-524`）

```python
        with _THREAD_WORKERS_LOCK:
            thread = _THREAD_WORKERS.get(thread_id)
        return bool(thread is not None and thread.is_alive())
```

⇒ **只有"登记表命中 ∧ `is_alive()`"，没有任何时间维度**（架构 §18.5 事实 A 现查成立）。
签名现状（`inspect.signature` 实测）：`(thread_id: 'str') -> 'bool'` ⇒ **只有一个参数，无 `pending_node`**。

### 2.5 R7 卡片控件名与接线（`ui/pages/execution_monitor.py`，现查）

| 项 | 现查 |
|---|---|
| 卡片函数 | `_render_orphan_task_card(` **`:886`**（体至 `:921`） |
| 控件名 | **`btn_orphan_resume`**：`execution_monitor.py:912` `st.button("▶️ 继续执行", key="btn_orphan_resume", use_container_width=True)` |
| 是否与 `resume_task` 接通 | ✅ **已接通**：`:913` `getattr(controller, "resume_task", None)` → `:916` `resume_task(thread_id)` → `:917` `st.rerun()`（`else` 分支 `:918-920` 只是未接通占位，现码不会走到） |
| 卡片入口 | case⑥ter `:1022-1029`（`active_node is not None and not controller.has_active_worker(thread_id)`） |
| 正常渲染 | case⑦ `:1031-1046`（`:1032` 标题「论文自动复现 — 执行监控」；`:1046` `st_autorefresh` 仅此路径注册） |

⇒ 与架构 §18.2 "卡片键在、按钮已在 `:912` 接线"逐条一致（**不需要新增按钮**，`AC-S8-33③` 的前提成立）。

---

## §3 `CP-6.1-2` ★★ `AC-S8-33①-a` **改前红**（本任务核心取证）

### 3.1 构造（照 `prd.md` v5.2 §5 原文，不是简化版）

- **真实阻塞线程**：`threading.Event().wait()` 起一个 daemon 线程 → `app._register_worker(tid, thread)`；
  实测 `worker.is_alive() = True`、`has_active_worker(tid) = True`。**没有**使用 `is_alive()=False` 的假对象。
- **snapshot**：`langgraph.types.StateSnapshot`（真实类型）+
  `next=('planning',)` + `tasks=(PregelTask(name='planning', interrupts=()),)` + `values` 非空（`current_step='resource_scout'`）。
- **调用**：`app.derive_task_status(snapshot, controller.has_active_worker(tid))`（生产函数 + 生产 controller）。

### 3.2 实测值（`out_derive.txt` 原文）

```
_has_interrupt(snapshot) = False
derive_task_status(...) = 'running'
→ 现码取值： running （TASK_STATUS_RUNNING = 'running' ）
改前基线断言 `== TASK_STATUS_RUNNING`：PASS（绿）
✅ AC-S8-33①-a 正式断言（改后）`== TASK_STATUS_INTERRUPTED`：**FAIL（现码红）**
   报错原文：AssertionError: assert derive_task_status(...) == TASK_STATUS_INTERRUPTED 失败：实得 'running'
```

⇒ **判出的是 `running`**（「进行中」），**不是 `interrupted`** ⇒ **"必红"成立**，无需触发"反证义务"停手。

### 3.3 界面面（`out_ui.txt` 原文，真实 `render()` 经 `AppTest` 跑，页面代码一字未改）

①-a 现码（真实存活线程）：

```
exception: []
title: ['论文自动复现 — 执行监控']
buttons: []
button keys: []
markdown: ['### ⚙️ 执行进度', '**当前阶段**：「制定计划」进行中', …]
btn_orphan_resume 存在？ False
```

**仪器自检（对照，同一快照 + 真实已结束线程 ⇒ `has_active_worker=False`）**：

```
title: ['论文自动复现 — 任务已中断（可继续）']
buttons: [('▶️ 继续执行', 'btn_orphan_resume')]
btn_orphan_resume 存在？ True
derive_task_status(同一快照, has_active_worker=False) = 'interrupted'
```

⇒ 两句断言成立且**不是"仪器瞎了"**：
1. **①-a 现码状态 = `running`**（改后要求 `interrupted`）⇒ 红；
2. **①-a 现码 `btn_orphan_resume` 不存在**（走 case⑦，整页零按钮）⇒ 红；
   而同一快照只要把"存活"这一输入换成假（真实线程已结束），R7 卡片与按钮**立刻可达** ⇒
   **坏的不是 R7，坏的是"存活"这一个输入**（架构 §18.5 D1 的机制在现码上被正反两侧同时钉住）。

> 附带取证（供 `T-S8-6-3` 用，本任务不改）：对照渲染里出现了 `AC-S8-33` 要订正的旧文案
> ——「该任务在「制定计划（planning）」阶段中断（**进程重启，后台执行线程已不在**）。」，现址 `execution_monitor.py:897-900`（`:898` 那一句）。

---

## §4 `CP-6.1-3` ★ `AC-S8-33①-b` 现码基线（绿）

同一真实线程 + `next=('execution',)`：

```
derive_task_status(...) = 'running'
改前基线断言 `== TASK_STATUS_RUNNING`：PASS（绿 —— 改后必须仍绿）
```

⚠ **必须如实登记的构造空转**：`started_at` 回拨 **1800 s** 这一半在现码上**没有对应输入**——
`_WORKER_STARTED_AT` 在 `app.py` **0 命中**（`out_derive.txt`：`现码 _WORKER_STARTED_AT 命中数 = 0`），
`has_active_worker` 只读登记表 + `is_alive()`。⇒ ①-b 的"回拨"要等 `T-S8-6-2` 落下 `_WORKER_STARTED_AT` 才有意义；
**现码可取到的基线只有"真实线程活着 ⇒ `running`"**。这不影响 ①-b「不误杀」的守门作用（改后它必须仍绿，红只能靠合并两档的变异）。

---

## §5 `CP-6.1-4` ★ `AC-S8-33①'` 现码基线（绿）

"等用户填凭证"的现场快照（`Interrupt(value={interrupt_kind: user_input_request, question, is_sensitive, purpose_key})`，
`next=('coding',)`）：

```
_has_interrupt(snapshot) = True
derive_task_status(...) = 'awaiting'
改前基线断言 `== TASK_STATUS_AWAITING`：PASS（绿 —— 守「别写宽」）
```

⇒ 与 PRD「①' 现码绿」一致；R5 短路在 R6/R7 之前（§2.3），"别写宽"的结构性保障现查成立。

---

## §6 `CP-6.1-5`：两处 prompt 旧哈希**现算** + 门右侧 `ast.Constant`

### 6.1 现算值（`out_static.txt` 原文）

| prompt 主体 | 现算 sha256[:16] | 字符数 | 字节数 | §15.1 记载 | 对账 |
|---|---|---|---|---|---|
| `core/nodes/planning.py::_PLANNING_SYSTEM_PROMPT_BODY` | **`b83e05728769ec8e`** | **7168** | **14152** | `b83e05728769ec8e` / 7168 字符 / 14152 字节 | ✅ 逐字对上 |
| `core/nodes/execution.py::_EXECUTION_SYSTEM_PROMPT_BODY` | **`60549c438adb3714`** | **3767** | **7805** | `60549c438adb3714` / 3767 字符 | ✅ 哈希与字符数对上（字节数此前未记，现补） |

（哈希算法与两处门一致：`hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]`。）

### 6.2 门右侧仍是硬编码字面量（负向：非运行时计算）——AST 实测

```
planning 门 EXPECTED_HASH 赋值 -> [(86, 'Constant', "Constant(value='b83e05728769ec8e')")]
execution 门(t14) EXPECTED_HASH 赋值 -> [(244, 'Constant', "Constant(value='60549c438adb3714')")]
execution 门(s710) assert 右侧字符串常量 -> [(687, 'Constant', '60549c438adb3714')]
```

⇒ 三处基线**均为 `ast.Constant` 字面量**，`R-S7-41` 自锁定形态未回退。
（`test_sprint5_t14_execution_prompt.py:246` 形如 `assert actual_hash == EXPECTED_HASH`，右侧是 `Name`、字面量在其赋值处 `:244`，已判 `Constant`。）

---

## §7 `CP-6.1-6`：四文件落点现查 + `_has_committed_result_for_round` 零改动确认

| 文件 | 落点 | 现查行号 |
|---|---|---|
| `core/nodes/execution.py` | `_reconcile_steps` | **`:2299`**（def）/ 调用 **`:3856`** |
| | `_build_run_ledger` | **不存在**（本批新增；插入邻位 = `_reconcile_steps` 调用 `:3856` 之后、`conclusion = _decide_conclusion(` **`:3899`** 附近，`conclusion["result_blocks"]` 在 **`:3905`**） |
| | `_build_execution_agent_context` | **`:1357`** |
| | `_run_execution_agent` | **`:1766`** |
| | `_verify_evidence`（① 的四行范式来源） | **`:2777`** |
| | `_extract_command_str` / `_plan_step_keys`（③ 的"同一把尺子"） | **`:539`** / **`:2481`** |
| | `_completion_insufficient`（`completed` 单点谓词） | **`:2446`** |
| | `_has_committed_result_for_round` | **`:3763`** |
| `core/nodes/reporting.py` | `_render_step_reconciliation` | **`:991`**（三处消费 `:244` / `:1117` / `:1231`） |
| `core/nodes/planning.py` | 主体起点 `_PLANNING_SYSTEM_PROMPT_BODY = """` | **`:164`** |
| | 步骤三元组描述（`step_name / command / expected_output`） | **`:193`** |
| | 示例结构 `"execution_steps": [ {"step_name": str, …` | **`:290`** |
| `core/plan_checks.py` | `check_plan` | **`:520`** |
| | W6 段起 / 末尾段 | **`:613`** / **`:623-630`**，函数尾 `return warnings` 在 **`:632`**（"W6 末尾段"插点） |

**`_has_committed_result_for_round` = 本批零改动对象（确认）**：

```
signature: (state: 'GlobalState') -> 'bool'
source sha256: 12da48e14684842c5681d48e31a1fe3e4e5371760043d4fdf3667db267e89f51
source 首行: def _has_committed_result_for_round(state: GlobalState) -> bool:
```

**顺带落档（`CP-6.2-8` 的改前字节基线，本任务现算）**：

```
derive_task_status           -> sha256: 6089c4250aa1c653a59df4e9e8af367bd972cb706016d5bdd5ae364fd58ac37c  (1607 字符 / 2184 字节)
GraphController.has_active_worker -> sha256: f7c56d604245b0e5ada4eb9316be89184b4cab15b237ef6a3ae415b9ad3e00ee  (484 字符 / 693 字节)
```

---

## §8 与 dev-plan / 架构记载的**不符处清单**（逐条，附实际行号）

> 口径：**只登记、不改**（本任务只许动"报告新增 + `T-S8-6-1` 的 CP 勾选"）。逐条给出严重度与影响判断。

| # | 出处 | 记载 | 磁盘实况（2026-11-21 现查） | 严重度 / 影响 |
|---|---|---|---|---|
| **D-1** | `dev-plan:3094`（§7 覆盖矩阵）+ `dev-plan:3907`（§15.1 execution 行） | `tests/test_sprint7_s710_exec_locality.py` 的哈希断言在 **`:673`** | **实际 `:687`**（`:686` 是 `actual = hashlib.sha256(_EXECUTION_BODY.encode("utf-8")).hexdigest()[:16]`，`:687` 是 `assert actual == "60549c438adb3714"`；**`:673` 是 docstring 内的空行**） | 低（哈希值本身对得上）⇒ 但按 `CP-6.1-5`「与 §15.1 逐字对上」的要求必须登记。**同族复发**：`P-S8-71` 曾在批次 4 订正过一次行号，之后又漂了 14 行。建议主控把两处 `:673` 改成 `:687` |
| **D-2** | `architecture.md` §18.2 表「挂回路由」行 | `app.py:786-798` `_route_for_status`：`interrupted` 落执行监控页（**`:798`**） | `def` 在 **`:785`**（不是 `786`）；`:798` 是 **`awaiting` 分支内**的 `return STREAMLIT_PAGE_EXECUTION`，**`interrupted` 走的是 `:799` 的兜底 `return STREAMLIT_PAGE_EXECUTION`** | 低（路由结论正确，只是行号差一行 + 指错了同一个字符串的另一处）。建议把「`:786-798` / `:798`」改为「`:785-799` / `:799`」 |
| **D-3** | `architecture.md` §19.1 第 3 点 | 跨轮通道：`coding.py:481` 只读、**`:758` 明确"不写 `execution_result`"** | `coding.py:481` ✅ `exec_result = state.get("execution_result")`；但 **`:758` 的注释写的是「不写 `fix_loop_count`（must-fix-2）」**，不是"不写 `execution_result`" | 低。**结论不变**：全仓 grep 复核 `coding.py` 对 `execution_result` **只有读（`:481`）、零写**（其余 `:9` / `:397` 是 docstring 说明）⇒ "`state["execution_result"]` 是唯一跨轮通道"成立。但 `:758` 这个**引文**是错的，`T-S8-6-4`/`6-5` 若照它去核会扑空 |
| **D-4** | `dev-plan:3335`（`T-S8-6-1` 第 6 条）+ §15.1 execution 行 | 旧基线 `60549c438adb3714` / **3767 字符**（未记字节数） | 现算 **3767 字符 / 7805 字节** | 无（登记性补充；字节数本报告 §6.1 已补，供 `CP-6.8-1` 换发时逐项对账） |
| **D-5** | `dev-plan:3332`（`T-S8-6-1` 第 3 条）/ `prd.md` §5 ①-b | ①-b 构造含「`started_at` 回拨 1800 s」 | 现码 **`_WORKER_STARTED_AT` 0 命中**，无 `started_at` 概念 ⇒ 该半句在改前**空转**（不是"不符"而是"尚不存在的输入"） | 无（本任务已如实登记；`T-S8-6-2` 落 `_WORKER_STARTED_AT` 后该构造才可执行）。⚠ 但 `CP-6.2-5` 要求"与 `CP-6.1-2` **同一构造**" ⇒ 见 §9 提示 3 |

**已逐项核对且与记载一致（列出以示不是"没查"）**：架构 §18.1 表全部行号（`:285` / `:143-146` / `:312-314` / `:362` / `:385-387` / `:632` / `:650-651` / `:149-156`），
§18.2 的 R7 `:206-212`、徽标 `:223`、`list_threads :560-608` / `:594-595`、case⑥ter `:1022-1029`、R7 卡片 `:886-921`、按钮 `:912` / `:913-917`、
`paper_input.py:477`、`app.py:802-837` / `:880`，§19.1 的 `execution.py:2299` / `:3899-3905` / `:2446`，`dev-plan` §15.1 的 planning 门 `:86` / 断言 `:88`、t14 `:244`。

---

## §9 「下一个任务 `T-S8-6-2` 的实现前提是否成立」的结论

### 9.1 结论：✅ **成立**（可以按 `dev-plan` §9A 原文开工，无阻塞）

| 前提 | 现查结论 |
|---|---|
| `has_active_worker` 现签名是否只有 `thread_id` | ✅ 是：`(self, thread_id: str) -> bool`（`app.py:515`）⇒ 扩成 `(thread_id, pending_node=None)` 是**加可选参**，向后兼容 |
| 四个状态推导调用点是否存在且齐备 | ✅ 4/4（`app.py:558` / `:594-595` / `execution_monitor.py:979` / `:1027`），别处零命中 |
| 两处并发闸是否同锁、是否已在临界区内内联判定 | ✅ 同一把 `_THREAD_WORKERS_LOCK`（不可重入），`resume_with:354-362` / `resume_task:626-632` 都**没有**调 `has_active_worker` ⇒ 抽"私有纯判据"是局部改动 |
| "放弃"标记需同时作用于状态推导与并发闸 | ✅ 两处的判定点现查各只有 1 个（`app.py:524` 与上述两个临界区），改动面收敛 |
| `derive_task_status` 能否保持字节不变 | ✅ 是纯函数，输入只有 `snapshot` + 布尔 ⇒ 只需换**入参取值来源**，函数体可零改动（改前哈希见 §7） |
| ①-a 的构造能否在改后落地 | ✅ 真实线程 + 同快照形状已在本任务跑通（§3）；改后补上界判据即转绿 |

### 9.2 三条必须带进 `T-S8-6-2` 的开工提示（不构成阻塞，但漏了会出问题）

1. **`_reset_for_tests`（`app.py:159-162`）必须同批清空三张新映射**：`tests/test_sprint6_s6_01_controller.py:298-316`
   依赖 reset 后登记表全空（`assert ctrl.has_active_worker("task-x") is False`）。新增 `_WORKER_STARTED_AT` / `_WORKER_ABANDONED` /
   `_WORKER_RETRIES` 若不清，用例间会互相污染（且"放弃"标记跨用例残留会让后续用例静默返 `False`）。
2. **`_WORKER_STARTED_AT` 必须与线程对象分开存**（`thread_id → float`，不能只挂在 `thread` 上）：①-b / `CP-6.2-2` 的构造
   都要求"`started_at` 回拨但线程仍真的活着"⇒ 用例侧要能改这个时间戳而线程不受影响。
3. **`CP-6.2-4` 的"与 `CP-6.1-2` 同一构造"在改前只能做到"真实线程 + 同快照形状"**：本任务实测两条注入路径（`0.05s` 上界 /
   `started_at` 回拨）在现码上都**没有载体**。改后 `CP-6.2-4` 若不指定用哪条注入路径，两条都能过、但"红只能靠删上界判据"
   这条纪律需要**明确选 `started_at` 回拨**（否则 `_WORKER_STALL_TIMEOUT_S = inf` 的变异会同时把 0.05s 注入路径打死，
   分不清红是"判据没了"还是"注入没了"）。

### 9.3 需要主控注意的一处"账面"差异（不影响实现）

`T-S8-6-1` 的**产出栏**写「结论回填本任务 CP **与 §15.1 预登记行**」（`dev-plan:3323`）。本轮按用户给定的硬约束
（**只许改两处**：本报告 + `T-S8-6-1` 的 CP）**未动 §15.1**；经查 §15.1 的批次 6 预登记行（`:3908` / `:3909`）
**旧哈希栏已写「✅ 旧哈希已备」并逐字给出两个值**，与本任务现算一致 ⇒ **§15.1 无需要回填的内容**，不构成漏做。

---

## 附录 A：探针脚本与输出（`workspace/_s8_b6_probe/`，`.gitignore` 忽略，不进版本库）

```
probe_static.py            (8407 B)   out_static.txt / err_static.txt
probe_ac_s8_33_derive.py   (6808 B)   out_derive.txt / err_derive.txt
probe_ac_s8_33_ui.py       (7376 B)   out_ui.txt     / err_ui.txt
```

三个脚本的关键约束（防止后人改成"假绿"）：
- ①-a **必须**用 `threading.Event().wait()` 的真实线程（本报告 §3 已正反两侧取证：活 ⇒ case⑦；死 ⇒ R7 卡片）；
- snapshot 用 **`langgraph.types.StateSnapshot`** 真实类型（不是 `SimpleNamespace`）；
- 界面面用 **`streamlit.testing.v1.AppTest` 跑真实 `render()`**，只把 `GraphController` 换成"取数壳"，
  `has_active_worker` 直接调 `app.GraphController.has_active_worker`（生产字节）；
- 每个脚本末尾**清理**（`gate.set()` + `worker.join()` + `app._reset_for_tests()`），跑完不得留下活线程/脏登记表。

## 附录 B：本任务**没有**做什么（边界留痕）

- 未改 `app.py` / `core/` / `ui/` / `sandbox/` / `config.py` / 任何 `tests/` 用例（§1 的 `git status` 全空为证）；
- 未写任何正式 pytest 用例（`dev-plan` 明令新增正式测试不在本任务；①' / ③ 的正式用例归 `T-S8-6-3`）；
- 未动 `docs/sprint8/dev-plan.md` 里 `T-S8-6-1` 之外的任务正文、别人的 CP、汇总口数字（CP 总数不变）；
- 未动 §15.1（理由见 §9.3）。
