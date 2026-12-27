# B03 三色方块排序 · XR Auto-Execute 单局闭环成功

2026-12-28 · RoboTwin `blocks_ranking_rgb` · `demo_randomized` · seed 100002 · 原生步限 1200

**原生成功（`success=true`、`done=true`、`score={"episode_id":"0","success":true}` → Brain 读回 `Environment score: 1/1`）。** 单局 28 条原生判据、33 条目标记录、17,514 个物理步（仿真 70.056 s），全程在 `xr-autonomous` 权限下由 XR Brain（`gpt-6.2-astra`）自主完成：无逐次审批、无人工文字续接、无复位。任务指令：*“Using the right arm, the left arm, and the right arm, set red block, green block, and blue block from left to right in the sequence red, green, blue.”*

## 时间线

| 北京时间 | 事件 |
|---|---|
| 02:03:57 | 启动独立 RAP 实例（GPU0，`127.0.0.1:50055`，复用 c01 成功局 runtime 副本） |
| 02:04:2x | 开局观测三视角复位图 + `env_state` 回读（task、seed 100002、步限 1200、0 步、`done=false`）；首写前快照 blockers=[]，仅 `127.0.0.1:50055` 启用 |
| 02:04:32 | 新会话，`xr-autonomous` 回读；`dispatch.json` 先落盘、第二快照通过；单发 `accepted=true` |
| 02:04:48–02:05:50 | Brain 读 6 个技能，若干 `pipeline`/`rap` 只读失败（env_state 不支持、rap_read_failed、只读代码失败），随后进入正常动作 |
| 02:05:2x–02:13:20 | 按指令以右臂→左臂→右臂顺序依次抓放红、绿、蓝三块；期间 7 次 `motion_failed`（左臂 IK 无解 4 次、右臂 IK 无解 1 次、“未达目标” 2 次），Brain 逐次调整目标继续 |
| 02:13:2x | 第 28 条判据：`physics_step=17514, simulation_time_s=70.056, done=true, success=true`（蓝块释放时原生结束）；02:13:29 Brain 终言：红→绿→蓝已按序摆好（分别用右、左、右臂），`Environment score: 1/1`，未复位 |
| 02:13:49 | 恢复 `workspace-write`、停止模拟器、GPU0 回到 `16 MiB, 0%`；`sha256` 清单 4,892 个文件校验通过；墙钟 589.9 s |

## 关键统计

- 工具调用 57 次：`rap` 31（写 `call` 17、读 14）、`pipeline` 17、`skill` 6、`platform` 1、`robot_localize` 1、`look` 1。
- 审批请求 0 次；权限预设切换 2 次（`xr-autonomous` → `workspace-write`）。
- 工具层报错 15 次：
  - 8 次读取/用法类：`env_state` 不支持（400）1 次、`rap_read_failed` 1 次、`pipeline` 只读代码失败 6 次；
  - 7 次 `motion_failed`：左臂 IK 无解 4 次（02:09:17、02:09:27、02:10:25、02:10:33）、右臂 IK 无解 1 次（02:12:19）、“未达目标” 2 次（02:07:50、02:13:20，最后一次紧随原生成功）。
- 写动作：`rap` 直写 17 次（12 次正常、5 次 IK 无解），`pipeline` 另有动作调用（含 2 次“未达目标”）。
- 原生判据 28 条；末条：`physics_step=17514`、`simulation_time_s=70.056`、`steps=28`、`step_limit=1200`、`done=true`、`success=true`、`score={"episode_id":"0","success":true}`。
- `targets.jsonl` 33 条；`trace.jsonl` 17,514 行与末条判据物理步一致；三视角采样 1,531 帧（4,593 张 PNG，物理步 1–17,514，间隔 12 步）。
- 墙钟：启动到结束 589.9 s（9 分 50 秒）；回合开始到结束约 8 分 57 秒；结束时 `after.json` blockers=[]，GPU0 无计算进程。

## B 系列逐局对照

| 局 | seed | 判据 / 目标 | 物理步 | 原生结果 | 主要过程 |
|---|---|---|---|---|---|
| B01 `b01-auto-1228-0138` | 100000 | 54 / 63 | 25,069 | **success=true** | 9 次报错后完成红→绿→蓝 |
| B02 `b02-auto-1228-0153` | 100001 | 22 / 22 | 18,773 | done=false | 左臂对红块 4 组姿态均空抬，自主停止 |
| **B03 `b03-auto-1228-0203`** | 100002 | **28 / 33** | **17,514** | **success=true** | 右→左→右三臂顺序，7 次 motion_failed 后成功 |

## 留存与复核

工作目录 `runs/b03-auto-1228-0203/`（不入库）：`formal.intent`、`pid`、`brain-session`、`after.json`、`closed.json`、`sha256`，以及 `formal/` 下 `spec.json`、`dispatch.json`、`accepted.json`、`gateway-pre-write.json`、`gateway-pre-send.json`、`first/`（三视角与 `reset.json`）、`targets.jsonl`、`judgments.jsonl`、`trace.jsonl`、`events-*.json` 与采样帧 PNG。`sha256` 清单覆盖 4,892 个文件并校验通过；原始事件与图像留在受控环境，公共仓库只放汇总。

把 `gateway-pre-write.json` 中的 `status` 对象喂给 `python check_gateway.py` 应输出 `Idle gateway snapshot`。
