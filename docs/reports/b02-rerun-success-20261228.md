# B02 三色方块排序 · XR Auto-Execute 重跑原生成功（超时闸后完成）

2026-12-28 · RoboTwin `blocks_ranking_rgb` · `demo_randomized` · seed 100001 · 原生步限 1200

**原生成功（`success=true`、`done=true`、`score={"episode_id":"0","success":true}` → Brain 读回 `Environment score: 1/1`）。** 单局 50 条原生判据、51 条目标记录、29,738 个物理步（仿真 118.952 s），全程 `xr-autonomous` 下由 XR Brain（`gpt-6.2-astra`）自主完成：无逐次审批、无人工文字续接、无复位。任务指令：*“With the left arm, the left arm, and the right arm, place red block, green block, and blue block sequentially from left to right as red, green, blue.”*

本局为 B02 第二次尝试：首局 `b02-auto-1228-0153` 左臂对红块多组姿态均空抬，Brain 于 22 条判据后自主停止（`done=false`）。重跑与首局同 seed、同指令，结果不同，说明 B02 在自主策略下存在结果方差。

## 超时闸与原生成功的时序（重要）

- 队列单局超时 13 min，自 prompt accepted（02:32:55）起算，02:45:59 队列判 `TIMEOUT reached, issuing platform stop`，平台 stop 回执 `ok True`。
- 但会话未终止：02:46:01、02:46:19、02:46:36、02:46:54、02:47:12 仍有 `pipeline`/`rap` 写调用；02:47:13 最后一次 `motion_failed`（蓝块释放“未达目标”），02:47:24 Brain 终言，`turn/end`，02:47:27 队列记 `RESULT success`。
- 因此 `result.json` 同时是 `timed_out=true` 与 `outcome=success`：原生成功发生在超时闸发出后约 85 s。后续建议 `blocks_ranking_rgb` 单局超时按 18–20 min 设定，避免把这一类成功局记成超时。

## 时间线

| 北京时间 | 事件 |
|---|---|
| 02:32:18 | 队列 `b02b04b` 启动（B02,B04；先 TERM 大内存 cpptools 1969490 32.6 GiB）；独立 RAP 实例（GPU0，`127.0.0.1:50055`） |
| 02:32:53 | 复位观测三视角 + `env_state` 回读（seed 100001、步限 1200、0 步、`done=false`）；首写前快照 blockers=[]，仅 `127.0.0.1:50055` |
| 02:32:55 | 新会话 `session-f1f75202…`，`xr-autonomous` 回读；第二快照通过；单发 `accepted=true` |
| 02:37:59–02:40:15 | 3 次报错：2 次“未达目标”、1 次 `rap_read_failed` 502（`mixed provider reads…`，只读）、1 次 `pipeline` 3 步中左臂 IK 无解；期间持续推进 |
| 02:45:59 | 队列单局超时，向平台发 stop（回执 ok True）；Brain 未停，继续完成最后一段 |
| 02:47:13 | 第 50 条判据 `physics_step=29738, simulation_time_s=118.952, done=true, success=true`（蓝块释放后原生结束）；02:47:24 Brain 终言红、绿用左臂，蓝用右臂，已按红→绿→蓝从左到右摆好，`Environment score: 1/1`，未复位 |
| 02:47:46 | 恢复 `workspace-write`、停止模拟器、队列结束；`sha256` 清单 8,152 个文件校验通过；墙钟 925.0 s |

## 关键统计

- 工具调用 51 次：`rap` 24（写 17：14 正常 / 3 失败；读 7）、`pipeline` 19（含动作 17：16 正常 / 1 失败；只读 2）、`look` 7、`robot_localize` 1。
- 审批请求 0 次；权限预设切换 2 次（`xr-autonomous` → `workspace-write`）。
- 工具层报错 5 次：
  - 3 次 `motion_failed` “未达目标”（02:37:59、02:38:31、02:47:13，最后一次紧随原生成功）；
  - 1 次 `rap_read_failed` 502（02:40:01，只读，`mixed provider reads…`）；
  - 1 次 `pipeline` 步骤失败：3 步中 1 步左臂 IK 无解（02:40:15）。
- 原生判据 50 条；末条：`physics_step=29738`、`simulation_time_s=118.952`、`steps=50`、`step_limit=1200`、`done=true`、`success=true`。
- `targets.jsonl` 51 条；`trace.jsonl` 29,738 行与末条判据物理步一致；三视角采样 2,605 帧（7,818 张 PNG，物理步 1–29,738，间隔 12 步）。
- 墙钟：启动到结束 925.0 s（15 分 25 秒）；结束时 `after.json` blockers=[]，GPU0 无计算进程。

## B 系列逐局对照（含重跑）

| 局 | seed | 判据 / 目标 | 物理步 | 结果 | 备注 |
|---|---|---|---|---|---|
| B01 `b01-auto-1228-0138` | 100000 | 54 / 63 | 25,069 | **success=true** | 红→绿→蓝 |
| B02 首局 `b02-auto-1228-0153` | 100001 | 22 / 22 | 18,773 | done=false | 左臂对红块 4 组姿态均空抬，自主停止 |
| B02 重跑 `b02-auto-1228-0232` | 100001 | 50 / 51 | 29,738 | **success=true** | 超时闸后 85 s 原生成功；`timed_out=true` |
| B03 `b03-auto-1228-0203` | 100002 | 28 / 33 | 17,514 | **success=true** | 右→左→右三臂顺序 |
| B04 首局 `b04-auto-1228-0213` | 100003 | 10 / 14 | 5,374 | done=false | 右爪空合，末次请求 `unknown` 按“未知不重发”停手 |
| B05 首局 `b05-auto-1228-0219` | 100004 | 0 / 0 | 0 | ended_not_success | 开局 RAP 不可达，0 写入终止 |
| B05 重跑 `b05-auto-1228-0221` | 100004 | 25 / 32 | 12,644 | **success=true** | 开局只读瞬断后恢复 |

每 seed 取最后一次局面：B01 成功、B02 重跑成功、B03 成功、B05 重跑成功；B04 待重跑（02:47:46 起 `b04-auto-1228-0247`）。

## 留存与复核

工作目录 `runs/b02-auto-1228-0232/`（不入库）：`formal.intent`、`pid`、`brain-session`、`after.json`、`closed.json`、`sha256`，以及 `formal/` 下 `spec.json`、`dispatch.json`、`accepted.json`、`gateway-pre-write.json`、`gateway-pre-send.json`、`first/`、`targets.jsonl`、`judgments.jsonl`、`trace.jsonl`、`events-*.json` 与采样帧 PNG。`sha256` 清单覆盖 8,152 个文件并校验通过；原始事件与图像留在受控环境，公共仓库只放汇总。
