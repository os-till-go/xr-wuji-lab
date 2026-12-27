# C01 双罐入盒 · XR Auto-Execute 单局闭环成功

2026-12-28 · RoboTwin `place_cans_plasticbox` · `demo_randomized` · seed 100000 · 原生步限 800

**原生成功（`success=true`、`done=true`、`score=1/1`）。** 单局 12 个动作、9,653 个物理步（仿真时间 38.612 s），全程在 `xr-autonomous` 权限下由 XR Brain（`gpt-6.2-astra`）自主完成：无逐次审批、无人工文字续接、无复位。上一局（`c01-auto-1227-2358`）首写收到未知回执，本局在相同任务、相同初态上跑完整圈。

## 时间线

| 北京时间 | 事件 |
|---|---|
| 00:33:49 | 启动独立 RAP 实例（GPU0，`127.0.0.1:50055`；runtime 复用上次 C01 副本，含逐物理步记录与每 12 步三视角采样） |
| 00:34:32 | 开局观测：三视角 RGB 摘要与双臂关节/末端状态和前次 C01 复位记录逐项相等；环境 0 步、`done=false` |
| 00:34:54 | 首写前的 `action_status` 快照：`idle`、`accepting_actions=true`、`blocked=false`、`reservation=null`，`check_gateway.py` 无阻塞项 |
| 00:35:04–00:35:16 | 新建会话，平台仅启用 `127.0.0.1:50055` 一个模拟器；会话权限切到 `xr-autonomous` 并回读；`dispatch.json` 先落盘再单发，`accepted=true` |
| 00:36:30 | 首次动作（双臂接近），写回执正常，首次产生 `targets.jsonl`、`trace.jsonl`、`judgments.jsonl` |
| 00:40:00 | 第 12 个动作（右夹爪张开 1.0）执行 39 步后触发原生 `done=true, success=true` |
| 00:40:15 | Brain 读取环境确认成功，汇报 `Environment score: 1/1`，会话回合正常结束 |
| 00:41:34–00:41:38 | 恢复会话权限 `workspace-write`，停止模拟器进程，GPU 释放，`sha256` 清单核验 2,744 个文件 |

## 动作序列

位置为世界系 xyz（米），姿态四元数保持 [-0.5, 0.5, 0.5, 0.5]。

| # | 指令内容 | 物理步增量 | 原生判据 |
|---|---|---:|---|
| 1 | 双臂移到 0.92 m（左 -0.16 / 右 0.25，y -0.09） | 978 | 未完成 |
| 2 | 双臂下降到 0.815 m | 568 | 未完成 |
| 3 | 双臂到罐上方 0.785 m（左 -0.182,-0.151 / 右 0.226,-0.151） | 2299 | 未完成；工具回执 `motion_failed` |
| 4 | 双侧夹爪闭合到 0.0 | 125 | 未完成 |
| 5 | 双臂带夹爪闭合抬升到 0.91 m | 2357 | 未完成；工具回执 `motion_failed` |
| 6 | 左臂移到盒上方 (0.003,-0.104,0.905) | 899 | 未完成 |
| 7 | 左臂下降到 0.835 m | 512 | 未完成 |
| 8 | 左夹爪张开到 1.0 | 125 | 未完成 |
| 9 | 左臂抬离到 (-0.16,-0.08,0.94) | 566 | 未完成 |
| 10 | 右臂移到盒上方 (0.006,-0.187,0.905) | 649 | 未完成 |
| 11 | 右臂下降到 0.816 m | 536 | 未完成 |
| 12 | 右夹爪张开到 1.0 | 39 | **done=true, success=true** |

第 3、5、12 条在工具层返回 `motion_failed`（`RoboTwin did not reach the requested target`），均带 `dispatched=true, outcome=terminal, executed=true`。前两条后 Brain 用 `look` 查看画面继续规划新目标；第 12 条在 39 个物理步后已触发原生成功，工具因夹爪未到 1.0 报未达标，Brain 随即读 `environment state` 确认 `success=true, done=true` 后结束。

## 工具与判据统计

- 工具调用 38 次：`rap` 20（12 次写动作 + 读状态/描述/观测），`pipeline` 7，`look` 6，`skill` 5。
- 审批请求 0 次；权限预设切换 2 次（进入 `xr-autonomous`、结束恢复 `workspace-write`）。
- 工具层报错 7 次：4 次为读取/用法错误（`env_state` 操作名不支持、两次 `pipeline` 读取失败、`rap state` 混合同步读 400/502），均未产生写入与物理步；3 次为上述 `motion_failed`。
- 原生判据 `judgments.jsonl` 共 12 条，前 11 条 `done=false, success=false`；第 12 条：`physics_step=9653`、`simulation_step=9653`、`simulation_time_s=38.612`、`steps=12`、`done=true`、`success=true`、`score={"episode_id":"0","success":true}`。
- `trace.jsonl` 9,653 行，与末条判据物理步一致；`targets.jsonl` 12 条；三视角采样 2,505 帧 PNG（835 时刻 × 3 视角，物理步 1–9,653，间隔 12 步）。
- 墙钟：进程启动到权限恢复约 7 分 46 秒；会话创建到回合结束约 5 分 11 秒；首次写动作到原生成功约 3 分 30 秒。

## 与上一局的对照

| 项目 | 上一局 `c01-auto-1227-2358` | 本局 `c01-auto-1228-0035` |
|---|---|---|
| 首写前网关快照 | 无记录 | 有：`idle`、无阻塞、`reservation=null` |
| 首次写入 | `unknown acknowledgement`，0 步 | 正常受理，978 步 |
| 网关状态 | `blocked: stream ended without confirmed stop` | 正常结束，`blocked=false` |
| 原生结果 | 未知（`done=false`，0 步） | `success=true, done=true`，12 动作 / 9,653 物理步 |

本局首写前快照与首写回执说明：网关空闲时，同一启动方式和同一运行时副本可以正常接受写入。上一局首写即被网关以「未确认停止」拒绝，更可能是上一次中断局遗留的停止屏障所致；因上一局没有首写前快照，这一因果仍属推断。后续每局都先保存首写前 `action_status` 快照并过 `check_gateway.py` 再提交任务。

## 留存与复核

工作目录 `runs/c01-auto-1228-0035/`（不入库）：`formal.intent`、`pid`、`brain-session`、`after.json`、`closed.json`、`sha256`，以及 `formal/` 下的 `spec.json`、`dispatch.json`、`accepted.json`、`gateway-pre-write.json`、`gateway-pre-send.json`、`first/`（三视角与 `reset.json`）、`targets.jsonl`、`judgments.jsonl`、`trace.jsonl`、`events-187.json` 和采样帧 PNG。`sha256` 清单覆盖 2,744 个文件并校验通过；原始事件与图像留在受控环境，公共仓库只放汇总。

把 `gateway-pre-write.json` 中的 `status` 对象喂给 `python check_gateway.py` 应输出 `Idle gateway snapshot`。
