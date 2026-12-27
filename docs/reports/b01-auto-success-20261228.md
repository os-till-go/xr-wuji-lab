# B01 三色方块排序 · XR Auto-Execute 单局闭环成功

2026-12-28 · RoboTwin `blocks_ranking_rgb` · `demo_randomized` · seed 100000 · 原生步限 1200

**原生成功（`success=true`、`done=true`、`score={"episode_id":"0","success":true}`）。** 单局 54 条原生判据、63 条目标记录、25,069 个物理步（仿真时间 100.276 s），全程在 `xr-autonomous` 权限下由 XR Brain（`gpt-6.2-astra`）自主完成：无逐次审批、无人工文字续接、无复位。任务指令：*“Position red block first, followed by green block, and end with blue block in a row from left to right.”*

## 时间线

| 北京时间 | 事件 |
|---|---|
| 01:38:57 | 启动独立 RAP 实例（GPU0，`127.0.0.1:50055`；runtime 复用 c01 成功局副本，含逐物理步 `trace` 与每 12 步三视角采样） |
| 01:39:2x | 开局观测：三视角复位图落盘、`env_state` 回读（task `blocks_ranking_rgb`、seed 100000、步限 1200、0 步、`done=false`）；首写前 `gateway-pre-write.json` blockers=[]，仅 `127.0.0.1:50055` 启用 |
| 01:39:33 | 新会话 `session-1bdd6e5d-d9f0-4959-b6ae-3abe05f56ac3`，`xr-autonomous` 回读；`dispatch.json` 先落盘、首写前第二快照通过；单发 `accepted=true` |
| 01:42:18 | 回合首事件（模型首步约 2 分 45 秒）；随后 Brain 以 `pipeline` 代码策略为主（31 次）、`look` 15 次、`rap` 3 次 |
| 01:42:2x | 第一次搬运（左臂抓红块，判据 1：1,539 步）；左/右臂交替完成抓取、搬运、放置，期间 7 次 IK 无解、1 次 schema 校验错、1 次未达目标，均换目标继续 |
| 01:53:10 | 第 54 条判据：`physics_step=25069, done=true, success=true` |
| 01:53:25 | Brain 终言：*“The blocks are arranged red → green → blue from left to right. RoboTwin reported done: true after 54 steps … Environment score: {"episode_id":"0","success":true}”*；回合 `turn/end`（completed） |
| 01:53:28–01:53:47 | 恢复 `workspace-write`、停止模拟器、GPU0 回到 `16 MiB, 0%`；`sha256` 清单 7,000 个文件校验通过；墙钟 887.2 s |

## 关键统计

- 工具调用 49 次：`pipeline` 31（含动作 29、只读 2）、`look` 15、`rap` 3（只读，无直写）。
- 审批请求 0 次；权限预设切换 2 次（`xr-autonomous` → `workspace-write`）。
- 工具层报错 9 次：
  - 7 次 IK 无解（左臂 01:45:22 1 次；右臂 01:48:25–01:50:10 共 6 次）；
  - 1 次 schema 校验失败（01:51:07 `arm.right.move_eef` 的 `target_pose` 仅给 6 个数、缺四元数分量，`schema_validation_failed`，`dispatched=false, outcome=not_dispatched`）；
  - 1 次 `RoboTwin did not reach the requested target`（01:53:10，紧邻最终成功）。
- 原生判据 `judgments.jsonl` 54 条（`steps` 1..54，物理步 1,539 → 25,069）；末条：`physics_step=25069`、`simulation_time_s=100.276`、`steps=54`、`step_limit=1200`、`done=true`、`success=true`、`score={"episode_id":"0","success":true}`。
- `targets.jsonl` 63 条；`trace.jsonl` 25,069 行与末条判据物理步一致；三视角采样 2,223 帧（6,669 张 PNG，物理步 1–25,069，间隔 12 步）。
- 墙钟：启动到结束 887.2 s（14 分 47 秒）；回合开始到结束约 11 分 10 秒；结束时 `after.json` blockers=[]，GPU0 无计算进程。

## 判据物理步轨迹

| steps | 物理步 | steps | 物理步 | steps | 物理步 |
|---:|---:|---:|---:|---:|---:|
| 1 | 1,539 | 19 | 9,635 | 37 | 16,816 |
| 2 | 2,205 | 20 | 10,177 | 38 | 16,941 |
| 3 | 2,330 | 21 | 10,901 | 39 | 17,604 |
| 4 | 2,531 | 22 | 11,380 | 40 | 18,319 |
| 5 | 2,715 | 23 | 11,505 | 41 | 18,444 |
| 6 | 2,840 | 24 | 12,121 | 42 | 18,914 |
| 7 | 3,345 | 25 | 12,745 | 43 | 19,337 |
| 8 | 4,397 | 26 | 13,177 | 44 | 19,813 |
| 9 | 5,146 | 27 | 13,302 | 45 | 21,299 |
| 10 | 5,655 | 28 | 13,740 | 46 | 21,740 |
| 11 | 5,780 | 29 | 13,865 | 47 | 22,246 |
| 12 | 6,312 | 30 | 14,314 | 48 | 22,604 |
| 13 | 6,858 | 31 | 14,439 | 49 | 23,031 |
| 14 | 7,683 | 32 | 14,914 | 50 | 23,535 |
| 15 | 8,159 | 33 | 15,039 | 51 | 24,011 |
| 16 | 8,284 | 34 | 15,571 | 52 | 24,435 |
| 17 | 8,945 | 35 | 15,696 | 53 | 24,945 |
| 18 | 9,510 | 36 | 16,156 | 54 | 25,069 |

## 与 C01、C 系列其余局对照

| 局 | 任务 | seed | 判据 | 物理步 | 原生结果 | 备注 |
|---|---|---|---:|---:|---|---|
| `c01-auto-1228-0035` | 双罐入盒 | 100000 | 12 | 9,653 | **success=true** | 同夜首个自动成功局 |
| `c02-auto-1228-0045` | 双罐入盒 | 100002 | 19 | 19,218 | done=false | 右臂连续 IK 无解 |
| `c03-auto-1228-0111` | 双罐入盒 | 100003 | 8 | 7,933 | done=false | 红罐试抬滑落丢失 |
| `c04-auto-1228-0117` | 双罐入盒 | 100004 | 36 | 18,451 | done=false | 罐滑落 + 盒被带倒 |
| `c05-auto-1228-0133` | 双罐入盒 | 100005 | 7 | 8,201 | done=false | 夹爪闭合后未见罐 |
| **`b01-auto-1228-0138`** | **三色排序** | **100000** | **54** | **25,069** | **success=true** | **新任务首个自动成功局** |

三色排序对视觉定位（颜色顺序）和双臂放置精度要求更高，单局判据数是 C01 的 4.5 倍；但 Brain 在 9 次工具报错（7 次 IK、1 次 schema、1 次未达目标）后仍自行调整到原生 `success=true`。

## 留存与复核

工作目录 `runs/b01-auto-1228-0138/`（不入库）：`formal.intent`、`pid`、`brain-session`、`after.json`、`closed.json`、`sha256`，以及 `formal/` 下 `spec.json`、`dispatch.json`、`accepted.json`、`gateway-pre-write.json`、`gateway-pre-send.json`、`first/`（三视角与 `reset.json`）、`targets.jsonl`、`judgments.jsonl`、`trace.jsonl`、`events-*.json` 与采样帧 PNG。`sha256` 清单覆盖 7,000 个文件并校验通过；原始事件与图像留在受控环境，公共仓库只放汇总。

把 `gateway-pre-write.json` 中的 `status` 对象喂给 `python check_gateway.py` 应输出 `Idle gateway snapshot`。
