# XR Auto-Execute 复测 · 首次移动前停止

2026-12-28 11:00–11:11（北京时间）。C03 和 C04 各受理一次。两局均未向物理 worker 派发动作，缺少原生任务判据。C04 停止未确认，队列暂停，C05、B02 未启动。没有可用于判断抓取能力的动作样本。

## 固定条件

测试基线为 [9337ed8](https://github.com/os-till-go/xr-wuji-lab/commit/9337ed8)，包含 [109c462](https://github.com/os-till-go/xr-wuji-lab/commit/109c462)，两版只有文档差异。使用固定子模块、RoboTwin、原始评测指令、三视角初态、XR Brain 直控和会话级 Auto-Execute。每局从正式复位验证起计 1200 秒，动作回执窗口 30 秒。没有重启运行中的平台、重发任务或修改模型提示。

每局从固定源码生成 runtime，先应用监测再插入录像钩子。运行前的 48 项回归测试通过。关节、抬升和正式复位均通过，诊断动作与正式局隔离。

| 重跑 | 成功直连 / 直连总数 | 平台先拒绝，随后通过 | 工具调用 / 返回 / 错误 | 模型回复 | 复位到 STOP | 正式物理步 |
|---|---:|---|---:|---:|---:|---:|
| C03 | 8 / 8 | 第 4 组通过 | 16 / 16 / 5 | 7 | 70.09 秒 | 0 |
| C04 | 18 / 18 | 第 9 组通过 | 13 / 13 / 4 | 7 | 190.75 秒 | 0 |

## 两处接口问题

1. **首次移动。** 两次平台策略记录都显示 `robo.move_to` 在读取当前末端位姿时抛出 ValueError，运动调用和动作回执均为零。固定版 [当前位姿读取](https://github.com/X-Square-Robot/xr-harness/blob/4156958d06ce5a6acf6c74662d5933430df7d534/xr-cerebellum/cerebellum/robot_mcp/src/robot_toolset_mcp/policy_motion.py#L110-L127) 需要成对的 `tcp_pose` 和 `tcp_reference`，或能核实单位、格式、坐标系与工具参考点的 `end_pose`。当前 [仿真能力声明](https://github.com/X-Square-Robot/xr-harness/blob/4156958d06ce5a6acf6c74662d5933430df7d534/rap-runtime/src/rap/adapters/robotwin/profiles.py#L44-L53) 中 state 的单位是 rad，move_eef 的单位是 m，缺少匹配的位姿元数据。两局还出现过 `clock_unaligned`，没有证据表明它导致了位姿校验异常。
2. **停止与回收。** C03 收到明确终态且网关释放。C04 先出现 RAP STOP，随后平台停止请求返回 HTTP 200，队列没有保存有效的停止终态回执。会话取消已受理，权限已恢复。队列在未取得网关释放证明时仍发出了回收信号。平台记录连接关闭，后续查询显示 `stop_unconfirmed=true`、`blocked=true`、`accepting_actions=false`。原始 STOP 的具体发起原因没有留存，不能从时序认定责任来源。未清除标记，未重新提交。

## 修正和验证边界

站点队列已改为先保存停止异常和网关快照，等待明确终态及释放后再回收。缺失回执、网关未确认停止或子进程身份不明时保留停止标记并暂停，不再次发送动作。修正后两端通过 7 项离线分支测试，含停止回执丢失、停止未确认和网关阻塞。未在新正式局验证，当前网关仍未放行。

使用固定版能力声明和位姿读取函数进行 6 项离线测试。左右臂仅给 end_pose 或另加 tcp_pose 都被拒绝，成对提供 tcp_pose 与测试参考点后通过。这里只验证读取条件，测试参考点不能用于实际运动。下次先核清原停止状态，再验证真实参考点，区分控制权交还与整局 Stop 的来源。不得通过清除 STOP、重发或重启平台绕过当前状态。B02 的停后写入回归仍待完成。
