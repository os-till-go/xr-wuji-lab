# XR 默认观测与动作末帧 · 2026-12-29

接续[原机核查](xr-b02-site-20261229.md)。先推送并核对了 `c91c4bb`。本轮只在新建的私有仿真副本上验证，不改 B02 或现场平台。

## 默认观测时钟复现

固定版 XR 的 `robot_get_obs()` 默认选择所有无需显式选项的状态和观测。启用与现场相同的 RoboTwin 步记录接口后，共有双臂、双夹爪、三路 RGB、聚合机器人状态、环境状态和环境记录帧 10 项。上轮显式读取的 4 项没有覆盖最后一项。

初次 CPU 回环使用 XR 的 RapClient 默认目标、平台观察服务和测试 worker。10 项一起读复现 `clock_unaligned`。逐源检查发现 9 项为 `runtime:unix`，只有 `environment.recording_frame` 为 `simulator:unix`。单独去掉该项的 9 项对照通过。无参数读取调用 `Steps.read(operation="status")`，返回记录器状态。原版 `training_source.py` 在本机生成了状态时间戳，却给它加上了采集帧的时钟标签。

私有副本现在按结果类型区分时钟。无帧状态沿用 runtime 的主机时钟，带真实帧的抓取保留原始时间戳与 `simulator:unix`。没有删除目标、重写时间或放宽 100 ms 限制。首次修复后 10 项回环通过。历史 B02 缺失失败批次的逐源样本，此处给出相同代码路径的复现。

## B01 独立抬升与三路末帧

15:23:24 至 15:24:01，使用共享 4090 的空闲卡和独立目录，复用已通过的 B01 抬升诊断作为复位参照。先比对三路初态图像和双臂状态。固定版 XR 的 MCP 工具经进程内观测服务和私有 RAP 回环访问 RoboTwin，使用随机端口和运行标识。没有使用现场网关、Brain 或模型。

| 阶段 | 物理步 | 默认目标 | 最大时间差 | MCP 图像块 |
|---|---:|---:|---:|---:|
| 第一次 robot_get_obs | 0 | 10 | 77.003733 ms | 3 |
| execute_action 回执 | 347 | 单次左臂抬升 | 同一次快照 | 3 |
| 第二次 robot_get_obs | 347 | 10 | 80.271433 ms | 3 |

双臂与环境状态的步号均一致。两次默认观测的记录器状态均为 active=false。末帧时间在原生裁判落盘与单次动作回复之间。第二次观测的 10 个样本均晚于回复，前视、左腕、右腕的原始 PNG 分别与动作末帧逐字节一致。XR 返回的展示图是 JPEG，应与原始 PNG 分开核验。

左臂世界 Z 轴目标抬升 10 mm，实测 9.903093 mm，位置误差 0.096919 mm。单次派发和单次回复，规划 97 步，稳定 250 步。XR 判定 arrival_confirmed，interaction=unverified。原生 done=false、success=false。本轮是接口诊断，没有完成抓取或排序。

## 私有网关内完成动作和交接

15:28:49 至 15:29:28，另建 B01、seed 100000、demo_randomized、mplib_RRT 实例。使用固定版 XR 的 Gateway、命令 RPC 和观测服务。临时 worker 仅预留这一个回环设备，强制动作通过网关。此前的[独立交接验证](xr-b02-site-20261229.md)只测过零动作停机，这次在同一实例里完成抬升、再观察和释放。

| 核对项 | 实测 |
|---|---|
| 动作前后 10 项时间差 | 79.188059 ms、70.808731 ms |
| 派发、原生裁判、回执 | 各 1 次，同一动作号，回执耗时 0.379495 s |
| 末端与原生状态 | 左臂抬升 9.903093 mm，第 347 步到位，任务未成功 |
| 三次取图 | 前、回执、后各 3 张，逐一验证 MCP JPEG 摘要，回执和后读逐路相同 |
| 交接 | 末次观测后主动撤销本次预留，收到 1 笔 Stop，双方请求号与操作号一致，succeeded、stopped=true |
| 释放后 | 网关无持有者或预留，原生步数仍为 347，停后无派发 |

在两个 GPU 目录中分别核验 XR 完整归档的文件摘要、动作编号和三张关键帧的原始 SHA-256。两组各三张末帧 PNG 均与本次后读逐字节一致，且与前读不同。两个 GPU 目录及最终两项 CPU 回环目录共 970 个文件，实验机和本机各验证一次 SHA-256 清单，均通过。现场 B02 原进程仍在监听，STOP 保留，导出清单及原始 264 项源文件再次核对通过。

## 策略预览对照

本机和实验机的测试 worker 上，固定版 `execute_policy` 调用无参数 `robo.observe()` 返回 10 项、3 张图。用同一左臂目标做两个独立的 `robo.move_to` 预览。显式指定现场出现过的 `position_tolerance_m=0.004`，上层函数接受参数，但生成的批次未通过下层 schema。返回 failed、无动作回执。另一组使用默认参数，返回 preview_ready。两组 motion_calls 均为 0，整个测试停在第 0 步。

后续生成命令应先读取该设备的 `move_eef.input`，只在用户意图允许原生默认值时使用默认参数。明确要求自定义容差时须报告设备不支持，禁止静默删参重发或放宽 1 mm 原生阈值。未改动平台通用接口或原评测提示词。

## 实现与适用范围

- `sim_budget.stage` 只改新建的 RAP 副本，遇到上游时钟代码变更会停止构建。已验证状态读和带采集时间的帧读分别保留各自时钟语义。
- `sim_watch.run_worker` 先落盘原生裁判。缺少 recording 时，在同一 worker 线程取一次三路快照，核对动作步数、双臂局号和仿真步，全部解码后保存为带校验值的 post_action 关键帧。已有 recording 原样保留。遇到 STOP、缺路、坏图或步号不符时报告 unavailable，保留动作结果，不重试。新目录中的 PNG 依赖平台与 worker 共享文件路径，只覆盖动作结束时刻，不提供过程视频。
- `verify_xr_pipeline.py` 用两个锁定子模块。GPU 测试走原版 move_to 构造器、MCP execute_action 和 robot_get_obs。CPU 对照另测 execute_policy。没有调用 Brain、原现场网关或模型，未测试完整策略连续决策。监测器与现场自定义录像钩子的组合尚未部署。
- 本机与实验机均通过 91 项 CPU 回归。本轮新增正式任务 0 局。B02 缺少旧交接的独立终态，继续 HOLD。本次私有网关由诊断脚本主动触发交接，不能据此推断历史交接的发起方。

## 复现

使用 Python 3.12、requirements.txt、PyYAML 6 和 MCP 1.30.0。下列首组只用 CPU。每次传入未创建的新输出目录。

```bash
python -m unittest discover -s tests -v
python verify_handoff.py --out runs/fixture-stop
python verify_xr_pipeline.py --gateway --out runs/fixture-xr
```

第二组需要配置好 ROBOTWIN_ROOT、ROBOTWIN_PYTHON、空闲 GPU 和本机可读写的独立目录。已有通过的 B01 抬升参照可直接复用。后两条分别启动一个全新实例，每条只执行一个抬升。检查失败时先读取本次目录中的 intent.json、receipt.json、motion.jsonl 和 artifacts，禁止按缺失摘要判断未执行。

```bash
python motion_probe.py lift --case B01 --arm left --xr-helper --planner mplib_RRT --sim-write --out runs/b01-lift
python verify_xr_pipeline.py --reference runs/b01-lift --sim-write --out runs/b01-direct
python verify_xr_pipeline.py --reference runs/b01-lift --sim-write --gateway --out runs/b01-gateway
```

核对 summary.json 的步数和图像摘要。网关模式另核 client-stop.json、rap-stop.jsonl 和 STOP。复现时具体耗时随负载变化，观测仍需满足 100 ms 上限。
