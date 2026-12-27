# B05 三色方块排序 · XR Auto-Execute 单局闭环成功（重跑）

2026-12-28 · RoboTwin `blocks_ranking_rgb` · `demo_randomized` · seed 100004 · 原生步限 1200

**原生成功（`success=true`、`done=true`、`score={"episode_id":"0","success":true}` → Brain 读回 `Environment score: 1/1`）。** 单局 25 条原生判据、32 条目标记录、12,644 个物理步（仿真 50.576 s），全程在 `xr-autonomous` 权限下由 XR Brain（`gpt-6.2-astra`）自主完成：无逐次审批、无人工文字续接、无复位。任务指令：*“Begin by placing red block on the left, then add green block to the right, and finish with blue block.”*

本局是 B05 第二次尝试：首局 `b05-auto-1228-0219` 因开局 RAP 对平台不可达，Brain 0 写入终止（详见 `rap-unavailable-20261228.md`）。

## 时间线

| 北京时间 | 事件 |
|---|---|
| 02:21:40 | 队列 `b05b` 启动独立 RAP 实例（GPU0，`127.0.0.1:50055`，复用 c01 成功局 runtime 副本；先 TERM 大内存 cpptools） |
| 02:22:12 | 复位观测三视角 + `env_state` 回读（seed 100004、步限 1200、0 步、`done=false`）；首写前快照 blockers=[]，仅 `127.0.0.1:50055` |
| 02:22:14 | 新会话 `session-7c68cacd…`，`xr-autonomous` 回读；第二快照通过；单发 `accepted=true` |
| 02:22:29–02:23:09 | 开局只读瞬断段（RAP 存活）：`env_state` 不支持（400）、2 次 `pipeline` 只读/未派发失败（`motion_calls=0`）、1 次 `rap_read_failed` 502（`mixed provider reads…`） |
| 02:23:16 | 首次右臂 `move_eef` 写入因 schema 校验失败未派发（缺四元数分量）；02:23:22 起正常写入 |
| 02:23:47–02:29:58 | 左右臂交替抓放红→绿→蓝块；期间 9 次 `motion_failed`（右臂 IK 无解 3、左臂 IK 无解 4、“未达目标” 2），Brain 逐次调整继续 |
| 02:29:58 | 第 25 条判据：`physics_step=12644, simulation_time_s=50.576, done=true, success=true`（蓝块释放后 RoboTwin 原生结束）；02:30:09 Brain 终言：红在左、绿在其右、蓝最后放右侧，`Environment score: 1/1`，未复位 |
| 02:30:12 | 恢复 `workspace-write`；02:30:29 停止模拟器、关闭队列；`sha256` 清单 3,608 个文件校验通过；墙钟 528.6 s |

## 关键统计

- 工具调用 54 次：`pipeline` 27（含动作 22：13 正常 / 9 失败；只读 5）、`rap` 18（写 `call` 6：4 正常 / 2 失败；读 12）、`skill` 6、`platform` 2、`robot_localize` 1。
- 审批请求 0 次；权限预设切换 2 次（`xr-autonomous` → `workspace-write`）。
- 工具层报错 14 次：
  - 开局瞬断/用法类 5 次：`env_state` 不支持 400 1 次、`pipeline` 只读/未派发失败 2 次、`rap_read_failed` 502 1 次、`move_eef` schema 校验失败 1 次（均在 02:22:29–02:23:16，RAP 未退出）；
  - 9 次 `motion_failed`：右臂 IK 无解 3 次（02:24:01、02:24:11、02:24:19）、左臂 IK 无解 4 次（02:27:31、02:27:39、02:27:52、02:28:04）、“未达目标” 2 次（02:25:22、02:29:58）。
- 原生判据 25 条；末条：`physics_step=12644`、`simulation_time_s=50.576`、`steps=25`、`step_limit=1200`、`done=true`、`success=true`。
- `targets.jsonl` 32 条；`trace.jsonl` 12,644 行与末条判据物理步一致；三视角采样 1,106 帧（3,318 张 PNG，物理步 1–12,644，间隔 12 步）。
- 墙钟：启动到结束 528.6 s（8 分 49 秒）；结束时 `after.json` blockers=[]，GPU0 无计算进程。

## B 系列逐局对照（含 B05 首局）

| 局 | seed | 判据 / 目标 | 物理步 | 原生结果 | 主要过程 |
|---|---|---|---|---|---|
| B01 `b01-auto-1228-0138` | 100000 | 54 / 63 | 25,069 | **success=true** | 红→绿→蓝 |
| B02 `b02-auto-1228-0153` | 100001 | 22 / 22 | 18,773 | done=false | 左臂对红块 4 组姿态均空抬，自主停止 |
| B03 `b03-auto-1228-0203` | 100002 | 28 / 33 | 17,514 | **success=true** | 右→左→右三臂顺序，7 次 motion_failed 后成功 |
| B04 `b04-auto-1228-0213` | 100003 | 10 / 14 | 5,374 | done=false | 开局只读瞬断后恢复；右爪空合，末次请求 `unknown` 按“未知不重发”停手 |
| B05 首局 `b05-auto-1228-0219` | 100004 | 0 / 0 | 0 | ended_not_success | 开局 RAP 对平台不可达，0 写入终止 |
| **B05 重跑 `b05-auto-1228-0221`** | 100004 | **25 / 32** | **12,644** | **success=true** | 开局只读瞬断后恢复，9 次 motion_failed 后完成红→绿→蓝 |

B 系列（去重后每 seed 取有效局）：B01、B03、B05 三局原生成功；B02、B04 两局 Brain 自主停止。

## 留存与复核

工作目录 `runs/b05-auto-1228-0221/`（不入库）：`formal.intent`、`pid`、`brain-session`、`after.json`、`closed.json`、`sha256`，以及 `formal/` 下 `spec.json`、`dispatch.json`、`accepted.json`、`gateway-pre-write.json`、`gateway-pre-send.json`、`first/`（三视角与 `reset.json`）、`targets.jsonl`、`judgments.jsonl`、`trace.jsonl`、`events-*.json` 与采样帧 PNG。`sha256` 清单覆盖 3,608 个文件并校验通过；原始事件与图像留在受控环境，公共仓库只放汇总。

把 `gateway-pre-write.json` 中的 `status` 对象喂给 `python check_gateway.py` 应输出 `Idle gateway snapshot`。
