# `T-S8-6-2` 面 A：resume 上界 + watchdog（`app.py` 单写者）

> **任务**：`docs/sprint8/dev-plan.md` **v1.4** §9A `T-S8-6-2`（`dev-plan:3347-3376`，CP-6.2-1 ~ 8）
> **验收对象**：`AC-S8-32` ①②③④ / `AC-S8-33` ①-a、①-b（+ ①' 反向守门）
> **执行人**：全栈开发代理　**日期**：2026-11-21　**基线 HEAD**：`7ddcc0d`（`docs(s8): 两处历史勘误行里的 s710 行号再订正…`）
> **环境**：`D:\study\auto_reproduction\.venv\Scripts\python.exe` = Python **3.11.9** / streamlit **1.58.0** / langgraph **1.2.16** / mypy **2.4.0**
> **文件边界**：`app.py`（主体，单写者）+ `ui/pages/execution_monitor.py`（**仅两处调用点补参**，`CP-6.2-7` 点名要求；无其它改动）
> **零改动自证**：`git diff -- config.py` **空**；`core/` / `sandbox/` / 其它 `ui/` / `tests/` 零改动。
> `git status --porcelain` = `M app.py` / `M ui/pages/execution_monitor.py` / `M docs/sprint8/dev-plan.md`（仅 CP-6.2-1~8 勾选）/ `??` 本报告。

---

## §0 一句话结论

✅ **面 A 落地，8 条 CP 全部成立**：`has_active_worker(thread_id, pending_node=None)` 单点改为
「登记表命中 ∧ `is_alive()` ∧ **未放弃**」，到点=``now - started_at > 该节点上界``⇒
**置 `_WORKER_ABANDONED` + 一次性 WARNING（上界值 / 已用时长 / thread_id / 当时节点）**，
**零杀线程、零 checkpoint 写**；两档上界 `1800.0` / `4 * SANDBOX_EXEC_TIMEOUT (=7200)` 落模块级且**派生**；
两处并发闸（`R-S8-47`）同步认"放弃"，且**临界区内零 `has_active_worker` 调用**（用私有纯判据）；
四个调用点全部补传 `snapshot.next[0]`；`derive_task_status` **函数体字节未变**
（sha256 仍 `6089c4250aa1c653…`）。

🔴 **改前必红 → 改后必绿（同一探针仪器，真实 `Event().wait()` 线程）**：

| 构造 | 改前（sha `09706c4e…`） | 改后（sha `a3714194…`） |
|---|---|---|
| `AC-S8-33①-a`（`next=('planning',)` + 回拨 1801 s） | **`'running'`**（红） | **`'interrupted'`**（绿）+ 监控页出现 **`btn_orphan_resume`** |
| `AC-S8-33①-b`（`next=('execution',)` + 回拨 1800 s） | `'running'`（绿） | **仍 `'running'`**（绿，不误杀） |
| `AC-S8-33①'`（有 interrupt 的等待输入） | `'awaiting'`（绿） | **仍 `'awaiting'`**（绿，别写宽） |

---

## §1 改动清单（逐处，含行号现查）

| # | 位置（改后现查） | 改了什么 |
|---|---|---|
| 1 | `app.py:34` / `:44` | `import time`；`from config import SANDBOX_EXEC_TIMEOUT`（**只读**，不改 `config.py`） |
| 2 | `app.py:144-165` | 三张映射 `_WORKER_STARTED_AT` / `_WORKER_ABANDONED` / `_WORKER_RETRIES`（`:154-156`）+ 两个上界常量（`:164-165`），**模块级**、**同一把锁** `_THREAD_WORKERS_LOCK` |
| 3 | `app.py:168-176` | `_node_stall_timeout(pending_node)`：`execution` ⇒ 长界；其余 ⇒ 短界；**`None` ⇒ 长界（保守）** |
| 4 | `app.py:179-192` | `_begin_worker_generation_locked(thread_id, *, retry)`：重置 `started_at`、清 `abandoned`、`retries` 清零 / 累加（**调用方必须已持锁**） |
| 5 | `app.py:199-211` | `_worker_alive_locked(thread_id)`：**私有纯判据**（命中 ∧ `is_alive()` ∧ 未放弃），并发闸与公开包装共用 |
| 6 | `app.py:214-234` | `_worker_expiry_locked(thread_id, pending_node)`：纯判据，返回 `None` 或 `(上界值, 已用时长, 当时节点)`；**不写映射、不记日志** |
| 7 | `app.py:237-240` | `_pending_node_of(snapshot)`：`snapshot.next[0]`（next 空 ⇒ `None`） |
| 8 | `app.py:243-277` | `_register_worker`（记 `started_at`/清 abandoned/retries 清零）、`_unregister_worker`（**只删 `started_at`**，保留 abandoned 直至新一代）、`_reset_for_tests`（**四张表全清**，`:274-277`） |
| 9 | `app.py:472-482`（`resume_with` 临界区） | 判据改 `_worker_alive_locked(thread_id)`；登记后 `_begin_worker_generation_locked(..., retry=True)`（`:480`） |
| 10 | `app.py:633-670`（`has_active_worker`） | 签名加 `pending_node: Optional[str] = None`；到点落 marker + **一次性** WARNING；返回值 = 「存活 ∧ 未放弃」 |
| 11 | `app.py:698-708`（`get_task_status`）/ `:745-747`（`list_threads`） | `derive_task_status(snapshot, has_active_worker(thread_id, _pending_node_of(snapshot)))` |
| 12 | `app.py:782-790`（`resume_task` 临界区） | 同 #9（`R-S8-47` 第二处） |
| 13 | `ui/pages/execution_monitor.py:979-984`（case⑤a） | 补传 `controller.get_phase(thread_id).get("active_node")` |
| 14 | `ui/pages/execution_monitor.py:1032`（case⑥ter） | 补传 `active_node` |

**文件哈希对账**：

```
改前 app.py  sha256 = 09706c4ea92a497599ddd95cd69fabcad9bd2370d829539a0d632e210eb4b23a  (48859 B)
改后 app.py  sha256 = a3714194dc55b776a2de04f48a2ac25b477fac2112c5e7caac3df674c58e1d3e  (58177 B)
改后 execution_monitor.py sha256 = 9e1f7fa8c3ed3c6fcc4973cd341e844400e548e2b45ef4ccaf53f9020b310149
git diff --numstat: 172/16 app.py, 7/2 ui/pages/execution_monitor.py
```

---

## §2 `CP-6.2-1`：两个常量落 `app.py`、值 `1800.0` / `7200.0`、**派生**、`config.py` 零改动

| 证据 | 实测 |
|---|---|
| `app._WORKER_STALL_TIMEOUT_S` | **`1800.0`** |
| `app._WORKER_STALL_TIMEOUT_EXECUTION_S` | **`7200`**（`== 7200.0`；`== 4 * SANDBOX_EXEC_TIMEOUT` ✅） |
| `app.SANDBOX_EXEC_TIMEOUT` | `1800`（`config.py:113` 既有常量，**只读**） |
| AST 结构（**派生**而非字面量） | `BinOp(Constant(4), Mult(), Name('SANDBOX_EXEC_TIMEOUT'))` ✅ |
| 两档不共用一个数 | `1800.0 != 7200` ✅ |
| `git diff -- config.py` | **空输出** ✅ |

🔴 **验红（本条点名句的实际可红性，见 §13 D-1）**：把长界写成字面量 `7200` ⇒ **值断言仍绿**（`7200 == 4*1800` 恒等），
只有 **AST 派生结构断言**红 —— 故本任务补了一条 AST 断言承载它，并用变异 `m5_literal_7200` 实测：
`FAIL CP-6.2-1e … [Constant(7200)]`，而 `CP-6.2-1b/1c` 仍 PASS（**证据在 §11**）。

---

## §3 `CP-6.2-2` ★ `AC-S8-32③`：不传节点 ⇒ 按长界（保守）

构造：登记表里有真实存活线程 + `started_at` **回拨 2000 s**（> 短界 1800、< 长界 7200）。

```
[实测] has_active_worker(tid)（未传节点） = True
[实测] derive_task_status(...) = 'running'
PASS  AC-S8-32③ 不传节点 ⇒ 按长界（仍 running）  [实得 'running']
```

🔴 **验红**：把默认分支改成短界（变异 `m4_default_short`：`if pending_node is None or …` → `if pending_node == "execution":`）
⇒ **`FAIL AC-S8-32③ … [实得 'interrupted']`**（正是"保守方向被改反"的形态）。

---

## §4 `CP-6.2-3` 🔴 放弃三件 + 零杀线程 + 零 checkpoint 写

**三件**（构造：真实阻塞线程 + `started_at` 回拨 1801 s + `pending_node="planning"`，**连续调用 3 次**）：

```
[实测] 3 次调用后 watchdog 告警条数 = 1
   > [watchdog:probe-t862-f] 后台线程等待超上界，放弃等待（不杀线程、不写 checkpoint）：上界=1800s 已用=1801s 当时节点=planning
[实测] _WORKER_ABANDONED 命中 = True
```

⇒ ① **置 `_WORKER_ABANDONED`** ✅　② **一次性 WARNING 含四项**（上界值 `1800s` / 已用 `1801s` /
thread_id `probe-t862-f` / 当时节点 `planning`）✅　③ **线程结束后 marker 仍保留**（直至新一代登记）✅

**零杀线程（静态，`app.py` 全文计数）**：

```
{'thread.kill': 0, '.kill(': 0, '_Thread__stop': 0, 'pthread_kill': 0,
 'PyThreadState_SetAsyncExc': 0, 'os._exit': 0, 'ctypes': 0, 'signal.pthread': 0}   ⇒ 一处都不出现 ✅
```

**零 checkpoint 写**：`app.py` 对 `update_state` / `aupdate_state` **命中 0**（改前也是 0，**零新增**）✅
（"放弃"只改推导输入：三张进程内映射，不碰 checkpoint。）

🔴 **验红**：删掉"置 `_WORKER_ABANDONED`"那一句（变异 `m6_no_marker`）⇒
`FAIL AC-S8-33①-a … [实得 'running']` + `FAIL CP-6.2-3c` + `FAIL CP-6.2-3d` + `FAIL CP-6.2-3a [3 条]`
（**与 dev-plan 点名句一致**：`has_active_worker(tid,"planning") is False` 会失败）。

> ⚠ 这一条**依赖返回值的定义方式**：`has_active_worker` 返回「存活 ∧ **未放弃**」（marker 成员判定），
> 而不是 `alive and expired is None`。后者在删掉 marker 那句后**仍会返回 False**（因为当次仍算出过期），
> dev-plan 点名的验红句就**不会红**。本实现取前者 —— 与架构 §19.6 "判据 = 登记表命中 ∧ `is_alive()` ∧ **未放弃**"
> 的措辞一致，也让该验红句真有牙。

---

## §5 `CP-6.2-4` ★★ `AC-S8-33①-a` 改后绿

构造（**与 `CP-6.1-2` 同一构造**：真实 `threading.Event().wait()` 线程 + 同快照形状；**注入路径 = `started_at` 回拨 1801 s**，
🔴 **不用 0.05 s 小上界**——否则 `= inf` 变异会同时打死注入路径，分不清红是"判据没了"还是"注入没了"，
`MEMORY` §3.11 / `T-S8-6-1` 报告 §9.2 提示 3）：

```
[构造] worker.is_alive() = True | started_at 回拨 = True
[实测] has_active_worker(tid, 'planning') = False
[实测] _has_interrupt(snapshot) = False
[实测] derive_task_status(snapshot, has_active_worker) = 'interrupted'
PASS  AC-S8-33①-a 状态 == interrupted
```

**界面面**（`streamlit.testing.v1.AppTest` 跑**真实** `render()`，页面代码一字不改）：

```
title: ['论文自动复现 — 任务已中断（可继续）']
buttons: [('▶️ 继续执行', 'btn_orphan_resume')]
btn_orphan_resume 存在？ True        ⇒ PASS 4 / FAIL 0
```

🔴 **验红**（`_WORKER_STALL_TIMEOUT_S = float("inf")`，变异 `m1_inf`）⇒
`FAIL AC-S8-33①-a … [实得 'running']` —— **回到改前状态**，同一句红。

---

## §6 `CP-6.2-5` ★★ `AC-S8-33①-b` 伴生仍绿（不误杀）

同一真实线程 + `next=('execution',)` + `started_at` 回拨 **1800 s**（越短界、未越长界）：

```
[构造] worker.is_alive() = True | started_at 回拨 = True
[实测] has_active_worker(tid, 'execution') = True
[实测] derive_task_status(snapshot, has_active_worker) = 'running'
PASS  AC-S8-33①-b 状态 == running（不误杀）
```

🔴 **验红**（合并两档：`_WORKER_STALL_TIMEOUT_EXECUTION_S = _WORKER_STALL_TIMEOUT_S`，变异 `m2_merge_tiers`）⇒
`FAIL AC-S8-33①-b … [实得 'interrupted']` **且** `FAIL AC-S8-32③ … [实得 'interrupted']`
（"分两档"的唯一验红方式，红由这两条共同承载 —— 与 PRD 一致）。

> ⚠ 边界口径（实测踩到的平台事实，见 §13 D-5）：Windows 的 `time.monotonic()` 是 `GetTickCount64`，
> **分辨率 15.625 ms** ⇒ "回拨恰好 1800 s"会落在 `elapsed == 1800.0` 上，`>` 比较不成立，
> **合并两档时该条不会红**（第一次跑就实测到了：`①-b` 在 `m2` 下仍 PASS）。
> 故计时改用 `time.perf_counter()`（QPC，~100 ns）⇒ `elapsed = 1800 + ε > 1800`，边界可判、确定性可复现。

---

## §7 `CP-6.2-6` ★ `R-S8-47`：两处并发闸都改 + 临界区内零 `has_active_worker`

**功能面**（放弃后按钮点得动，不静默）：

```
[实测] 放弃后 resume_task(tid) = True          ⇒ PASS CP-6.2-6a
[实测] _WORKER_RETRIES[tid] = 1                ⇒ PASS 续跑计数累加（K=1）
[实测] 未放弃 + 有存活 worker ⇒ resume_with(tid) = False   ⇒ PASS CP-6.2-6b（闸门没有被打松）
[实测] 放弃后 resume_with(tid) = True          ⇒ PASS CP-6.2-6c
```

**静态面**（AST：`with _THREAD_WORKERS_LOCK:` 块内的调用集合）：

```
resume_with: 临界区内调用 = ['_begin_worker_generation_locked', '_worker_alive_locked', 'logger.warning']
resume_task: 临界区内调用 = ['_begin_worker_generation_locked', '_worker_alive_locked', 'logger.warning']
PASS  CP-6.2-6d 两处临界区内零 has_active_worker
PASS  CP-6.2-6e 两处临界区读的是私有纯判据 _worker_alive_locked
```

🔴 **验红**：只改 `has_active_worker`、把两处临界区改回 `existing.is_alive()`（变异 `m9_gates_unchanged`）⇒
`FAIL CP-6.2-6a`（按钮在、点了没反应）+ `FAIL CP-6.2-6c` + `FAIL CP-6.2-6e ×2`。
反向（往临界区里插一句 `has_active_worker`，变异 `m10_gate_calls_public`）⇒
`FAIL CP-6.2-6d … ['resume_with:481','resume_task:790']`（该变异**会真自锁**，故只用 AST 探针 `check_6d.py` 取证）。

---

## §8 `CP-6.2-7`：四个调用点全部补传 `snapshot.next[0]`

| 调用点 | 改后传参 |
|---|---|
| `app.py:708` `get_task_status` | `self.has_active_worker(thread_id, _pending_node_of(snapshot))` |
| `app.py:747` `list_threads` | 同上 |
| `execution_monitor.py:980` case⑤a | `controller.has_active_worker(thread_id, controller.get_phase(thread_id).get("active_node"))` |
| `execution_monitor.py:1032` case⑥ter | `controller.has_active_worker(thread_id, active_node)` |

```
app.py 内 has_active_worker(thread_id, ...) 命中数 = 2
execution_monitor.py 内 has_active_worker(thread_id, ...) 命中数 = 2
两侧单参调用残留 = []                              ⇒ PASS CP-6.2-7a / 7b / 7c / 7d
```

🔴 **验红**：把 `get_task_status` 改回不传（变异 `m7_drop_node`）⇒
`FAIL CP-6.2-7a [1]` + `FAIL CP-6.2-7c [['has_active_worker(thread_id)']]` + `FAIL CP-6.2-7d [1 处]`。

> 改前基线（同一探针）：`app.py` 2 处、`execution_monitor.py` 2 处**全是单参** ⇒ 4 个 FAIL（§10）。

---

## §9 `CP-6.2-8`：`derive_task_status` 函数体字节未变 + 顺序 + 零新增状态/字面量

```
derive_task_status sha256 = 6089c4250aa1c653a59df4e9e8af367bd972cb706016d5bdd5ae364fd58ac37c
字符数 = 1607 | 字节数 = 2184        （与 T-S8-6-1 报告 §7 的改前基线**逐字相同**）
R1~R7 引用下标: FAILED 772 < CANCELLED 870 < AWAITING 1274 < DONE 1426 < NO_REPORT 1477 < RUNNING 1540 < INTERRUPTED 1577  ✅
TASK_STATUS_* 常量数 = 7（零新增）    ✅
函数体内字符串字面量（去 docstring）= ['cancelled_by_user','current_step','error','next','report_path','values']  ✅（零新增）
```

🔴 **验红**：在函数体里加一行 `pass`（变异 `m8_derive_pass`）⇒
`FAIL CP-6.2-8a … [51e1476c0fb3081f…]`（哈希变）—— 字节冻结有牙。
（"新增一个 `TASK_STATUS_*` ⇒ 计数断言红"由 `CP-6.2-8c` 承载，本轮未做该变异，理由：常量计数是纯静态断言，红点即计数，无需变异演示。）

---

## §10 三条构造的**实测值**（改前 / 改后，同一探针仪器）

| 构造 | 改前（`09706c4e…`） | 改后（`a3714194…`） | 判据 |
|---|---|---|---|
| ①-a：真实阻塞线程 + `next=('planning',)` + `interrupts=0` + 回拨 1801 s | `has_active_worker(tid,'planning') = True` ⇒ **`'running'`**；页面「执行监控」、**buttons = []** | `has_active_worker = False` ⇒ **`'interrupted'`**；页面「任务已中断（可继续）」、**buttons = [btn_orphan_resume]** | 改前红 → 改后绿 |
| ①-b：同线程 + `next=('execution',)` + 回拨 1800 s | `'running'` | **`'running'`** | 两向都绿 |
| ①'：有 interrupt 的等待输入（`user_input_request` 四键） | `'awaiting'` | **`'awaiting'`** | 两向都绿 |
| `AC-S8-32③`：不传节点 + 回拨 2000 s | `'running'` | **`'running'`**（按长界） | 两向都绿 |

**探针汇总**（同一脚本改前 / 改后各跑一次；改前 = 把 `bak/app.py.orig` 换回、跑完立即 `Copy-Item` 还原并校验 sha）：

```
改前：derive PASS 13 / FAIL 4    UI PASS 1 / FAIL 3
改后：derive PASS 41 / FAIL 0    UI PASS 4 / FAIL 0
```

改前的 4 个 FAIL = ①-a（红）+ `CP-6.2-7a/7c/7d`（尚未补传节点）；改前的 3 个 UI FAIL = 无 `btn_orphan_resume` / 未走 R7 卡片 / 落 case⑦。
**除这些"改后才有"的能力外，①-b、①'、`AC-S8-32③` 在改前也是绿的**（守门基线，符合 PRD）。

---

## §11 变异清单与还原证明

**铁律遵守**（`MEMORY` §二·五）：备份落**工作区内** `workspace/_s8_b6_watchdog/bak/app.py.panea`（size **58177 > 0** 已断言）；
每次变异**先把备份字节读进内存**再写目标；还原用 `shutil.copyfile` / `Copy-Item`（不截断目标）；还原后现算 sha256 比对。

| # | 变异 | 预期红（dev-plan 点名） | 实测 |
|---|---|---|---|
| `m1_inf` | `_WORKER_STALL_TIMEOUT_S = float("inf")` | `CP-6.2-4`（①-a 回到 `running`） | ✅ `FAIL AC-S8-33①-a [实得 'running']`，共 9 FAIL |
| `m2_merge_tiers` | `_WORKER_STALL_TIMEOUT_EXECUTION_S = _WORKER_STALL_TIMEOUT_S` | `CP-6.2-5`（①-b）+ `AC-S8-32③` | ✅ `FAIL AC-S8-33①-b [实得 'interrupted']` + `FAIL AC-S8-32③ [实得 'interrupted']`，共 7 FAIL |
| `m3_no_rollback`（探针侧 `--no-rollback`） | 去掉 ①-a 的 `started_at` 回拨 | 证"红/绿由回拨承载" | ✅ ①-a 回到 `'running'`（**仅此 1 条 FAIL**，其余 40 PASS） |
| `m4_default_short` | 不传节点的默认分支改成短界 | `CP-6.2-2` | ✅ `FAIL AC-S8-32③`（1 FAIL） |
| `m5_literal_7200` | 长界写成字面量 `7200` | `CP-6.2-1` | ✅ `FAIL CP-6.2-1e [Constant(7200)]`；⚠ `CP-6.2-1b/1c` **仍 PASS**（见 §13 D-1） |
| `m6_no_marker` | 删掉"置 `_WORKER_ABANDONED`" | `CP-6.2-3` | ✅ `FAIL AC-S8-33①-a` + `CP-6.2-3a/3c/3d/3e`，共 7 FAIL |
| `m7_drop_node` | `get_task_status` 改回不传节点 | `CP-6.2-7` | ✅ `FAIL CP-6.2-7a/7c/7d`（3 FAIL） |
| `m8_derive_pass` | `derive_task_status` 里加一行 `pass` | `CP-6.2-8` | ✅ `FAIL CP-6.2-8a [51e1476c0fb3081f…]`（1 FAIL） |
| `m9_gates_unchanged` | 两处临界区改回 `existing.is_alive()` | `CP-6.2-6` | ✅ `FAIL CP-6.2-6a/6c/6e×2`，共 6 FAIL |
| `m10_gate_calls_public` | 临界区内插 `has_active_worker`（**会自锁**） | `CP-6.2-6d` 反向 | ✅ `check_6d.py` → `FAIL … ['resume_with:481','resume_task:790']`（静态探针，不执行闸门） |

**还原证明**（每次变异 `finally` 里强制还原，`restore` 内置 sha 断言）：

```
APPLIED m10_gate_calls_public (count=2) bak_sha=a3714194dc55b776…
RESTORED ok sha256=a3714194dc55b776a2de04f48a2ac25b477fac2112c5e7caac3df674c58e1d3e
app.py sha256=a3714194dc55b776a2de04f48a2ac25b477fac2112c5e7caac3df674c58e1d3e
bak    sha256=a3714194dc55b776a2de04f48a2ac25b477fac2112c5e7caac3df674c58e1d3e
VERIFY OK: 与改后定稿逐字节一致
```

**`git` 面**（全部变异跑完后现查）：

```
$ git status --porcelain
 M app.py
 M ui/pages/execution_monitor.py
$ git diff --stat
 app.py                        | 184 ++++++++++++++++++++++++++++++++++++++----
 ui/pages/execution_monitor.py |   9 ++-
 2 files changed, 175 insertions(+), 18 deletions(-)
$ git diff -- config.py
（空输出）
```

⇒ **还原后与"改后定稿"逐字节一致**（sha 相等），变异未留残留。

> ⚠ **过程中发生过一次"变异态残留"（如实登记）**：首次驱动脚本用 `2> file` 重定向 stderr，
> 在 `$ErrorActionPreference = "Stop"` 下被 PowerShell 当成 `NativeCommandError` 抛出，
> **probe 未跑、restore 未执行**，`app.py` 停在 `m1_inf` 变异态（`d8fc4733…`）。
> 处置：立即 `mutants.py restore`（从备份 `shutil.copyfile`）→ sha 回 `b2930d13…`（当时的定稿），
> 并把驱动脚本改为**每轮 `try/finally` 强制还原** + stderr 改 `*>` → 之后 10 个变异全部自动还原成功。
> 备份 size/sha 断言使这次事故零代价（`MEMORY` §二·五 铁律 1/2/3 全部生效）。

---

## §12 相关套件 + mypy

**测试**（`PYTHONUTF8=1`，`.venv\Scripts\python.exe -m pytest`）：

```
tests/test_sprint6_s6_01_controller.py
tests/test_sprint6_s6_01_execution_monitor.py
tests/test_sprint6_s6_02_progress.py
tests/test_sprint6_s6_06_query_params.py
tests/test_sprint6_s6_06_reconnect.py
tests/test_sprint6_s6_07_task_list_page.py
tests/test_sprint6_s6_07_task_status.py
tests/test_sprint3_e1.py
tests/test_sprint3_e1_reinforce.py
tests/test_sprint5_s5_08_routing.py
tests/test_sprint5_t23_degrade_button.py
--------------------------------------------------------------
176 passed, 2 skipped in 4.41s        （2026-11-21 16:24:40 现跑，对"改后定稿"字节）
```

（说明：`dev-plan` 与本任务口述里的 `test_sprint6_s6_04*` **不存在**（现查 `tests/` 只有 `s6_01/02/06/07`），
故按"消费 `has_active_worker` / 任务状态 / 监控页 / 公开方法集合"的依赖面选套件；**全量回归留到 `T-S8-6-8` 收口**。）

**mypy**（`mypy.ini` 既有口径）：

```
$ .venv\Scripts\python.exe -m mypy
Success: no issues found in 28 source files                       ← 零错误

$ .venv\Scripts\python.exe -m mypy app.py
Found 5 errors in 2 files (checked 1 source file)                 ← 与改前基线**逐条相同**
  app.py:128 × 2 [typeddict-item]（改前在 :126，因 +2 行 import 下移；同一处既有错误）
  ui/components/llm_config_form.py:185/197/317 × 3（既有错误，与本任务无关）
```

> `mypy.ini` 的 `files = core` 不含 `app.py` / `ui/`；为证明**零新增错误**，额外用 `mypy app.py`（显式路径）
> 对改前 / 改后各跑一次，错误数均为 **5 / 2 文件**、条目与文案逐条相同。

---

## §13 与架构 / 文档的**不符处 / 需主控注意**（只登记，不自行改设计）

| # | 出处 | 记载 | 磁盘实况 / 本任务选择 | 严重度 / 建议 |
|---|---|---|---|---|
| **D-1** | `dev-plan:3369`（`CP-6.2-1` 验红栏） | "把 7200 写成字面量…⇒ `assert _WORKER_STALL_TIMEOUT_EXECUTION_S == 4 * SANDBOX_EXEC_TIMEOUT` 失败" | 🔴 **该断言不会失败**：字面量 `7200` 与 `4 × 1800` **值相等**（`MEMORY` §3.11 同族：验红项与它守的缺陷无因果）。本任务补了一条 **AST 派生结构断言**（`CP-6.2-1e`）并用 `m5_literal_7200` 实测它能红；点名句本身仍是恒绿 | **中**。建议主控把该句改成"AST 断言：RHS 必须是 `4 * SANDBOX_EXEC_TIMEOUT` 的 `BinOp`"，否则后人会以为已验红 |
| **D-2** | `architecture.md` §19.6 裁定 1bis 第 4 点 vs 同节两档表 | 第 4 点："不传 ⇒ 按长界"；表格行："其余全部（…以及 **`next` 为空的边角**）⇒ 短界 1800" | `next` 为空时调用点只能传 `None`（没有节点名可传）⇒ 本实现落**长界**。**影响为零**：`next` 为空时 R4 先判（`done`/`no_report`），`has_active_worker` 的返回值不参与判定 | **低**。建议架构把该表格行改成"`next` 为空且**无调用点**（R4 先行）"，或明确"传空串 ⇒ 短界" |
| **D-3** | `architecture.md` §19.6 落点行 | "`_register_worker`（记 `started_at`、清 abandoned、**累加 retries**）" | `_register_worker` **只有 `start_task` 一个调用点**（`resume_with` / `resume_task` 在各自临界区直接写登记表）⇒ 若只在 `_register_worker` 累加，续跑次数永远不涨。本实现：**新任务（start_task）`retries = 0`；resume_with / resume_task 各 `+1`** ⇒ `§19.8` 的 `K` 可直接读（"本次是第 K 次继续"），语义自洽 | **低**（实现口径登记）。若主控要"代际序号（含首启）"，是一行改动；**请 `T-S8-6-3` 按"续跑累计次数"消费 `_WORKER_RETRIES`** |
| **D-4** | `dev-plan:3357-3359` | 长界值 `7200.0` | `4 * SANDBOX_EXEC_TIMEOUT` 中 `SANDBOX_EXEC_TIMEOUT` 是 `int` ⇒ 求值为 **`7200`（int）**，`7200 == 7200.0` 成立；为保住"**派生**"的逐字形态，未写成 `4.0 *` 或 `float(...)` | **无**（类型/值均兼容 `float` 形参） |
| **D-5** | 平台事实（非文档） | 边界构造"回拨 1800 s 越短界" | 🔴 **Windows `time.monotonic()` 分辨率 15.625 ms**（实测 5000 次连续调用**只有 1 个不同值**）⇒ `elapsed` 量化到 15.6 ms，"恰好 1800"常落在 `elapsed == 1800.0`，`>` 不成立 ⇒ **合并两档的变异不会红**（首次实测复现）。故计时改 `time.perf_counter()`（QPC ~100 ns）。**建议 `T-S8-6-8` 的用例不要假设 `monotonic` 分辨率，也不要写 `elapsed >=` 之外的边界期望** | **中**（影响后续用例写法，已实测） |
| **D-6** | 本任务口述 | "测试：…`test_sprint6_s6_04*` 等" | 现查 `tests/` **无 `test_sprint6_s6_04*`** 文件（`s6_01/02/06/07` 才有） | **无**（按依赖面选套件，见 §12） |

**已逐项核对且与记载一致**：架构 §18.5 事实 A（`has_active_worker` 无时间维度——本任务补上）、
§19.6 裁定 1bis 的两档与"按 `snapshot.next[0]` 判"、裁定 2 的禁止清单（零命中）、裁定 3 的"派生不合并"、
§19.8 的"不写 checkpoint / 不新增第八态 / 并发闸两处 / 临界区不得调公开方法"、
`dev-plan` CP-6.2-1~8 的落点与验红栏（除 D-1 外）。

---

## §14 给后续任务的三条提示

1. **`T-S8-6-3`（面 B 文案/留痕）**：`K` = `app._WORKER_RETRIES[thread_id]`（**续跑累计次数**，见 D-3），
   `N` = 上界值换算分钟 —— 注意**分档**（`execution` 时 7200 ⇒ 120 分钟），不要写死 30。
2. **`T-S8-6-8`（收口）**：常驻用例若要注入小上界，**同时**可用 `monkeypatch.setattr(app, "_WORKER_STALL_TIMEOUT_S", 0.05)`
   或 `app._WORKER_STARTED_AT[tid] -= 1800`；但 **`AC-S8-33①-b` 的"不误杀"必须用回拨**（`= inf` 变异才能分得清，见 §5）。
   跨用例**必须** `app._reset_for_tests()`（四张表已全覆盖）。
3. **状态口径**：到点后**没有**任何"新状态"或"新按钮"——用户看到的是既有 `interrupted` + 既有「继续执行」；
   如果发现某处想新增第八态 / 新按钮，说明走错了（架构 §19.8 四条不许）。

---

## 附录 A：探针 / 变异脚本与输出（`workspace/` 下，`.gitignore:11` 已忽略，不进版本库）

```
workspace/_s8_b6_watchdog/
  probe_panea_derive.py      判定面探针（40+ 条断言；支持 --no-rollback = 变异 m3）
  probe_panea_ui.py          界面面探针（AppTest 跑真实 render()）
  check_6d.py                临界区内零 has_active_worker 的 AST 静态探针（m10 用）
  mutants.py                 apply/restore/verify-only（字节级替换 + sha 断言）
  bak/app.py.orig            改前备份（48859 B，sha 09706c4e…）
  bak/app.py.panea           改后定稿备份（58177 B，sha a3714194…）
  out_derive_pre.txt / out_ui_pre.txt     改前实测（同一仪器）
  out_derive_post.txt / out_ui_post.txt   改后实测（PASS 41/0、4/0）
  out_mut_*.txt / out_m3_no_rollback.txt  10 个变异的实测输出
  out_mut_m10_check6d.txt                 m10 的静态红点
```

**脚本的防假绿约束**：① 线程必须是**真实存活**的 `threading.Event().wait()` 线程；② snapshot 用 langgraph 真实
`StateSnapshot` / `PregelTask`；③ 界面面用 `AppTest` 跑真实 `render()`，只把 `GraphController` 换成"取数壳"，
`has_active_worker` 直接调生产方法；④ 每个脚本末尾清理（`gate.set()` + `join()` + `_reset_for_tests()`）。

## 附录 B：本任务**没有**做什么（边界留痕）

- 未改 `core/` / `config.py` / `sandbox/` / `tests/`（`git diff` 为证）；
- 未改 `ui/pages/execution_monitor.py` 的**任何**文案 / 控件（面 B 归 `T-S8-6-3`；`AC-S8-33③` 的控件计数基线仍在原样）；
- 未新增 `TASK_STATUS_*` / `current_step` 字面量 / 按钮 / 决策种类 / 流程分支；
- 未写正式 pytest 用例（新增用例归 `T-S8-6-8`；本任务只出证据 + 探针）；
- 未 commit（工作区改动留给主控收口；备份与 sha 对账已保证可回退）。
