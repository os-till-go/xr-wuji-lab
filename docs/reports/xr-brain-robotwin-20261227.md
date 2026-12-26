# XR Brain 单局实测｜RoboTwin 敲击方块

2026-12-27 · 北京时间 · XR-Harness 4156958d · 单局隔离仿真

**Brain 已通过 xr 路由调用 aws/gpt-6.2-astra。本局未完成任务。** 右臂首个末端移动请求在规划阶段返回 HTTP 502。环境最后一次读数为 success=false、done=false，动作 0/400，物理步 0。Agent 结束了会话回合，环境仍处于非终局。按任务是否达成记 0/1，环境未给出独立的终局数值分。

## 输入与输出

| 部件 | 输入 | 输出与责任 |
|---|---|---|
| 启动器与 RAP | robotwin --sim-write，beat_block_hammer，demo_clean，seed 0 | 隔离回环实例，episode 0，22 项能力。提供前视图和环境状态，负责动作下发 |
| XR-Harness | 站点模型、已有 profile、仿真实例 | 备份后合并默认路由。使用随部署提供的 Node 24。doctor core 通过，Brain 5008、平台 5006、邮箱 5057 及代理可用 |
| 视觉探针 | 当前局前视 PNG、物体识别问题、单个识别工具 | 同一模型的 chat/completions 返回 HTTP 200，耗时 5.17 秒，finish_reason 为 tool_calls，参数识别出 hammer。该次独立探针由部署端直接发往网关 |
| Brain | 敲击任务、首帧、仿真工具返回 | 读取技能、检查场景与双臂状态，生成右臂目标，失败后复读环境并结束 |
| Cerebellum | 工具目录与 Brain 调用 | 提供 platform、motion、look、rap、pipeline、robot_localize。路由到选定的仿真实例，传回动作结果 |
| RoboTwin | 规划请求、环境状态查询 | 判据要求锤头与方块目标点在两个水平轴上的偏差均小于 2 cm，且两物体接触。末次观测未达成 |

## 调用与回执

首轮 Brain 在本地校验时返回 UNSUPPORTED_REASONING_EFFORT。部署配置同时禁用了推理等级并显式指定 off。去掉默认项中的显式等级后，重新启动并核对运行时模型，沿用同一会话与同一仿真局。期间一次空内容续接被拒，随后用文字继续原任务。全程一次环境初始化，零次 reset。

Brain 共调用 12 次工具，11 次正常返回。skill 4 次，rap 5 次，pipeline 2 次，robot_localize 1 次。两次 pipeline 用于查询描述。唯一运动写入为右臂 move_eef。先前的独立通用状态探测因混合数据源同步限制返回 502，按目标单独读取环境状态成功。

| 时间 | 会话事件 | 结果 |
|---|---|---|
| 00:02:20 | 59–60 | 生成运动请求，等待单次批准 |
| 00:04:33 | 61–62 | 确认隔离执行器后放行。平台返回 HTTP 502、motion_failed、terminal，平台记录耗时 435.805 ms，审批等待另计 |
| 00:04:38 | 66–67 | 回读 steps=0、simulation_step=0、physics_step=0、success=false、done=false |
| 00:04:45 | 72 | Brain 停止。未重发运动请求，未补局 |

写回执包含 dispatched=true 和 executed=true，accepted_sequence 与 executed_sequence 均为 0。实际运动以环境物理步计。错误为 CuroboPlanner 缺少 plan_step_lim。适配器取到路径后访问该字段，本地 RoboTwin 仅在 MplibPlanner 中初始化它，异常发生在物理执行循环之前。此次 502 来自动作链。闭环模型请求的逐次 HTTP 状态未独立采集。

## 复核与下一步

现场已保存默认路由检查、首帧、会话事件、写回执和校验清单。仿真进程退出，端口和 GPU 已释放。原先登记的仿真端离线，在线切回返回 503。停栈备份后移除本次临时连接并恢复原选择，重启后 doctor 通过。默认模型继续使用 xr。

下一步先核清 Curobo 的原生路径预算，在离线测试中验证两类规划器的路径长度检查，再验证仿真运动回执。单局数据只支持定位执行故障。

核查源码见 [RAP 规划与执行](https://github.com/X-Square-Robot/xr-harness/blob/4156958d/rap-runtime/src/rap/adapters/robotwin/worker.py#L206) 和 [上一轮隔离验证](xr-brain-gate-20261226.md)。
