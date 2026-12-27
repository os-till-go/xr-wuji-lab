# B04 三色方块排序 · XR Auto-Execute 重跑原生成功

2026-12-28 · RoboTwin `blocks_ranking_rgb` · `demo_randomized` · seed 100003 · 原生步限 1200

**原生成功（`success=true`、`done=true`、`score={"episode_id":"0","success":true}` → Brain 读回 `Environment score: 1/1`）。** 单局 31 条原生判据、42 条目标记录、19,145 个物理步（仿真 76.58 s），全程 `xr-autonomous` 下由 XR Brain（`gpt-6.2-astra`）自主完成：无逐次审批、无人工文字续接、无复位。任务指令：*“With the right arm, the left arm, and the left arm, place red block, green block, and blue block sequentially from left to right as red, green, blue.”*

本局为 B04 第二次尝试：首局 `b04-auto-1228-0213` 在开局只读瞬断后右爪空合、末次抓取请求 `unknown` 按“未知不重发”停手（10 条判据后自主停止）。重跑同 seed、同指令，直接完成红→绿→蓝。

## 时间线

| 北京时间 | 事件 |
|---|---|
| 02:47:46 | 队列 `b02b04b` 续跑（先 TERM 大内存 cpptools 2007416 28.0 GiB）；独立 RAP 实例（GPU0，`127.0.0.1:50055`） |
| 02:48:2x | 复位观测三视角 + `env_state` 回读（seed 100003、步限 1200、0 步、`done=false`）；首写前快照 blockers=[]，仅 `127.0.0.1:50055` |
| 02:48:22 | 新会话 accepted，`xr-autonomous` 回读；第二快照通过；单发 `accepted=true` |
| 02:50:33–02:51:26 | 右臂 7 次 `motion_failed`（右臂 IK 无解），逐次调整目标 |
| 02:52:08–02:59:58 | 左臂 4 次 IK 无解（02:54:05、02:56:39、02:56:48、02:58:36）与 2 次“未达目标”（02:52:08、02:59:56）；右臂先放红块，左臂放绿、蓝块并微调绿块对齐成红–绿–蓝 |
| 03:00:09 | 第 31 条判据 `physics_step=19145, simulation_time_s=76.58, done=true, success=true`（蓝块/绿块释放后 RoboTwin 原生结束）；03:00:09 Brain 终言：右臂放红、左臂放绿与蓝并调整绿对齐成红–绿–蓝，`Environment score: 1/1`，未复位 |
| 03:00:27 | 恢复 `workspace-write`、停止模拟器、队列结束；`sha256` 清单 5,344 个文件校验通过；墙钟 759.6 s，`timed_out=false` |

## 关键统计

- 工具调用 48 次：`rap` 37（写 `call` 28：17 正常 / 11 失败；读 9）、`pipeline` 10（含动作 10：8 正常 / 2 失败）、`look` 1。
- 审批请求 0 次；权限预设切换 2 次（`xr-autonomous` → `workspace-write`）。
- 工具层报错 13 次（全为 `motion_failed`）：右臂 IK 无解 7 次（02:50:33–02:51:26 连续 7 次）、左臂 IK 无解 4 次（02:54:05、02:56:39、02:56:48、02:58:36）、未达目标 2 次（02:52:08、02:59:56）。
- 原生判据 31 条；末条：`physics_step=19145`、`simulation_time_s=76.58`、`steps=31`、`step_limit=1200`、`done=true`、`success=true`。
- `targets.jsonl` 42 条；`trace.jsonl` 19,145 行与末条判据物理步一致；三视角采样 1,674 帧（5,022 张 PNG，物理步 1–19,145，间隔 12 步）。
- 墙钟：启动到结束 759.6 s（12 分 40 秒）；结束时 `after.json` blockers=[]，GPU0 无计算进程。

## B 系列逐局对照（全部局）

| 局 | seed | 判据 / 目标 | 物理步 | 结果 | 备注 |
|---|---|---|---|---|---|
| B01 `b01-auto-1228-0138` | 100000 | 54 / 63 | 25,069 | **success=true** | 红→绿→蓝 |
| B02 首局 `b02-auto-1228-0153` | 100001 | 22 / 22 | 18,773 | done=false | 左臂空抬，自主停止 |
| B02 重跑 `b02-auto-1228-0232` | 100001 | 50 / 51 | 29,738 | **success=true** | 超时闸后 85 s 原生成功；`timed_out=true` |
| B03 `b03-auto-1228-0203` | 100002 | 28 / 33 | 17,514 | **success=true** | 右→左→右三臂顺序 |
| B04 首局 `b04-auto-1228-0213` | 100003 | 10 / 14 | 5,374 | done=false | 右爪空合，末次请求 `unknown` 停手 |
| **B04 重跑 `b04-auto-1228-0247`** | 100003 | **31 / 42** | **19,145** | **success=true** | 右臂 7 次 IK 失败后完成 |
| B05 首局 `b05-auto-1228-0219` | 100004 | 0 / 0 | 0 | ended_not_success | 开局 RAP 不可达，0 写入终止 |
| B05 重跑 `b05-auto-1228-0221` | 100004 | 25 / 32 | 12,644 | **success=true** | 开局只读瞬断后恢复 |

**B 系列每 seed 末次全部原生成功（5/5）**：B01、B02 重跑、B03、B04 重跑、B05 重跑。首局 3 成功 2 自停，重跑把 B02、B04 补成成功；B05 首局为 RAP 瞬断零写入。

## 留存与复核

工作目录 `runs/b04-auto-1228-0247/`（不入库）：`formal.intent`、`pid`、`brain-session`、`after.json`、`closed.json`、`sha256`，以及 `formal/` 下 `spec.json`、`dispatch.json`、`accepted.json`、`gateway-pre-write.json`、`gateway-pre-send.json`、`first/`、`targets.jsonl`、`judgments.jsonl`、`trace.jsonl`、`events-*.json` 与采样帧 PNG。`sha256` 清单覆盖 5,344 个文件并校验通过；原始事件与图像留在受控环境，公共仓库只放汇总。
