# 自动执行队列中的 `rap_unavailable` 瞬断（C03/C04/C05 三次失败尝试）

2026-12-28 01:01–01:05 · RoboTwin `place_cans_plasticbox` · `demo_randomized`

## 结论

01:01–01:05 之间连续三个自动执行单局在 Brain 回合开始后 15–30 秒内出现 `rap_unavailable`：RAP 服务器进程在 `127.0.0.1:50055` 上消失（端口关闭，进程成僵尸），Brain 在 0 次写入后自主结束。三局全部 0 写动作、0 判据、0 物理步，均未进入任务执行。**原因未确定**；同 runtime、同 seed 在 01:11 重跑即正常推进，排除该 seed/初态必现问题。

| 局 | 启动 | 首写前快照 | 会话/提交 | 报错时刻 | 结果 |
|---|---|---|---|---|---|
| `c03-auto-1228-0101` | 01:01:17 | blockers=[] | 01:01:55 | 01:02:10 首次 `rap` 调用：`rap status` 502 `rap_unavailable`（连接 `127.0.0.1:50055` 失败） | 0 写 / 0 判据 / 0 步 |
| `c04-auto-1228-0102` | 01:02:35 | blockers=[] | 01:03:14 | 01:03:29 `pipeline describe` / `rap` 调用失败 | 0 写 / 0 判据 / 0 步 |
| `c05-auto-1228-0104` | 01:04:02 | blockers=[] | 01:04:37 | 01:04:54 `pipeline describe` 失败；01:04:59 `rap describe` 503 `source_unavailable`（Describe unavailable） | 0 写 / 0 判据 / 0 步 |

三次的共同点：开局 `first/` 复位观测成功（三视角 PNG 与 `env_state` 回读均已落盘，`task/seed/step_limit` 正确、0 步、`done=false`）；`gateway-pre-write.json` 与 `gateway-pre-send.json` blockers 均为空、仅 `127.0.0.1:50055` 启用；`xr-autonomous` 回读成功；`accepted=true`。之后 RAP 失联，Brain 读到错误后没有再试写动作。

## 现场证据

- 复跑前逐秒采样（`c03` 期间同法观察 `c05`）：进程状态由 `Ssl`（监听中）变为 `Zs`（僵尸），同一时刻 `ss -ltn` 中 `:50055` 的监听消失。说明 RAP 进程**被外部结束或自行异常退出**，不是队列主动停止。
- 三局 `formal.log` 均只有 `RAP debug console http://127.0.0.1:50055/` 一行，无 Python traceback；`formal/worker.log` 仅 SAPIEN Vulkan 与 Warp 的两条告警（健康局 `worker.log` 在动作后还会有 `RAP planner requested=...` 行，这三次没有动作所以没有）。
- 平台 `platform.log` 在对应时刻记录 `rap_describe_client ... code UNAVAILABLE`（`status-v1` 01:02:10、`occupancy-v1` 01:02:13 等），与 Brain 收到的 502 一致。
- 队列结束时 `after.json` blockers=[]，GPU0 回到 `16 MiB, 0%`；队列日志的 `processes still alive after TERM` 注记即上述僵尸进程（`/proc/<pid>` 仍存在但状态 Z，`kill` 无效），随后被父进程回收。

## 排除项（受控小实验）

1. **单独启动同配置 RAP（GPU0，seed 100003，同 runtime 副本，无 Brain 会话）**：端口 34.0 s 就绪，`capture_first` 成功，服务器存活到 184 s 时由脚本发 `SIGTERM`，退出码 0，无早亡。→ RAP 空闲本身稳定。
2. **逐步调用平台 API（无 prompt）**：`machines` → `action_status` → `session/create` → `/permission xr-autonomous` → `page`，每步后 4 s 检查，RAP 全程存活（到 72 s 脚本结束），无阻塞。→ 不是这几个平台调用触发。
3. **同 case/seed 重跑**：01:11:29 启动 `c03-auto-1228-0111`，01:12:04 复位，01:12:06 会话与提交，01:12:56 起正常写入并持续产生判据与物理步。→ 不是 C03 的初态或 runtime 副本必现问题。

## 未确定与下一步

- 三次死亡都发生在**向 `xr-brain` 会话提交 prompt 后的回合内**（平台侧出现 Brain 活动：`skill` 加载、`pipeline` 调用等），但单独无 prompt 的压力测试不复现。机制未定，推测与平台在该时间窗内的短暂状态（例如上一局停止后的残留、或平台侧对 RAP 的健康检查/清理路径）有关，属 UNKNOWN。
- 若后续再出现：保留逐秒进程/端口采样与 `platform.log` 对应时段，并对比「提交 prompt 但 Brain 不做任何工具调用」的对照，以区分是 prompt/会话活动触发还是平台内部周期任务触发。
- `stop_server` 的存活判定可改进：`/proc/<pid>/stat` 状态为 `Z` 时应视为已退出并按 `Popen.returncode` 记录信号，避免把进程被外部终止误记为“TERM 后仍存活”。

## 02:14–02:21 后续观察（B04、B05）

同一现象在 B 系列队列（`b0305`）再次出现，形态分两种：

- **`b04-auto-1228-0213`（seed 100003）：短时只读不可用后恢复。** 02:14:26 提交 prompt；02:14:41–02:15:38 连续出现 `pipeline describe` 失败、`env_state` 400、`rap describe` 503 `source_unavailable`（`wuji-lab-sim Describe unavailable (ValueError)`）、`rap state` 502 `rap_read_failed`、若干只读 `pipeline` 失败；02:15:25 起 `rap state/obs/describe` 恢复 `ok`，之后 10 次写/判据正常推进，本局于 02:19:33 自主停止（另有 5 次右臂 IK 无解、1 次参数用法错）。RAP 进程未退出。
- **`b05-auto-1228-0219`（seed 100004）：同 C03–C05 的 0 写入终止。** 02:20:28 提交 prompt；02:20:57 前后 RAP 对平台不可达（`robo.env_state()` 等调用失败）；02:21:02 Brain 称“所选 `wuji-lab-sim` 拒绝 RAP 连接，无法取得新观测或位姿”，未发运动命令即结束；本局 0 写 / 0 判据 / 0 步，02:21:20 结束（墙钟 87.5 s）。02:21:40 以同 runtime、同 seed 重跑 `b05-auto-1228-0221`。

补充到「下一步」：B04 的恢复过程说明该不可用可以是秒~分钟级的瞬态（平台侧 `Describe`/状态读失败），RAP 未退出；当它恰好落在 Brain 第一步读状态时会直接触发 Brain 的“拒绝连接→停手”分支。若能在 Brain 侧或编排层对首个只读失败做一次有间隔的重读（不重发写动作），可把这类 0 写入终止变成可继续的局；这属于工程增强建议，未在本夜改动。

## 留存

三局目录在受控环境 `runs/` 下（`c03-auto-1228-0101`、`c04-auto-1228-0102`、`c05-auto-1228-0104`，各约 5 MB，含 `closed.json`、`events-*.json`、`first/`、`sha256`）；诊断脚本与日志在 `local/auto/diag_rap_death.py`、`local/auto/diag_steps.py`、`local/auto/diag/`（不入库）。B04/B05 首局各自目录 `runs/b04-auto-1228-0213`、`runs/b05-auto-1228-0219`。
