# XR-Harness 第二阶段联调｜2026-12-26

**隔离仿真的 RAP 停止请求完成。Brain 计分局 0，环境评分缺失。** 沿用上一轮的 beat_block_hammer、demo_clean、seed 0。仅做静止状态下的协议检查，未训练或调用硬件。

## 模型接入

目标网关为 https://aigw.vivo.xyz 。本机和仿真端分别执行一次无鉴权 GET /v1/models，均返回 HTTP 401，响应如下。

```json
{"error":{"message":"Authentication Error, No api key passed in.","type":"auth_error","param":"None","code":"401"}}
```

本次终端缺少从对话到服务的保密注入通道。未携带用户凭据，凭据有效性、真实模型 ID、图片输入与工具调用均未知。图片请求和模型决策请求均为 0。Brain 默认路由待设置，工具目录待从 Brain 侧核对。

## 输入、输出和中间部件

| 部件 | 输入 → 输出 | 责任与本轮结果 |
|---|---|---|
| 工作台 | 设备登记、执行角色、任务指令 → 任务入口和状态 | 负责选主与路由。未切换现有执行器 |
| XR-Harness | 站点配置与任务请求 → 服务编排、代理连接和运行记录 | 单独启动允许写入的 RoboTwin RAP 实例。上层任务派发待验 |
| 摄像头和状态接口 | 仿真场景 → 前视、双腕 RGB 与双臂状态 | 负责观测时间和完整性。本轮未向模型传帧 |
| Brain 与视觉代理 | 指令和观测 → 动作或结束请求 | 负责策略与工具选择。待鉴权和视觉工具探测 |
| RAP 控制协议 | Describe → 能力目录，Write → 操作回执 | 发现 8 项写能力。客户端直连仿真实例发送一次 robot.stop |
| RoboTwin 适配器与环境 | 控制目标 → 仿真步、状态和评分 | 本次仅查询停止时状态。无运动目标，无终局评分 |
| 旧部署推理客户端 | 图像、关节与提示 → 动作块 | 上轮已验证合成输入解码。执行端回执条件仍缺失，未重跑 |
| 本地控制器与发布线程 | 动作块 → 分侧臂手目标 | 上轮仅证实本地线程退出。旧部署停稳需独立测量 |

## 回执核对

沿用 lab.py robotwin --sim-write 的写权限设置，独立回环端口和输出目录。启动前核对空卡和端口，先保存意图，再核对 Describe 的运行标识。唯一一次 Write 返回 completed、succeeded、stopped=true，响应耗时约 6 ms。服务退出码 0，复查端口释放、该卡计算进程为空。

固定版本 4156958d 的 RobotwinAdapter.stop 捕获并忽略 worker 异常，worker 的 stop 分支只执行 env.env_state()。本次没有在途轨迹或速度采样，无法据此判定运动中制动效果。核查入口为 [适配器](https://github.com/X-Square-Robot/xr-harness/blob/4156958d/rap-runtime/src/rap/adapters/robotwin/adapter.py#L79) 与 [仿真工作进程](https://github.com/X-Square-Robot/xr-harness/blob/4156958d/rap-runtime/src/rap/adapters/robotwin/worker.py#L451)。现场留存发送意图、请求与回执、退出记录、日志及 SHA256 清单。

## 续跑条件

通过站点私密配置注入凭据后，用带鉴权的模型列表核对 ID。用一张真实仿真帧要求模型调用指定的无副作用工具，检查 HTTP 200、工具名与参数。设置默认模型并在隔离站点核对 Cerebellum 目录和执行角色。复核发送账后，由任务接口发起一局，关联写回执、步数与环境判据。若列表无匹配项，请网关侧确认部署名或权限。若图片或工具请求失败，记录脱敏响应后核对相应能力授权。
