# XR Wuji Lab

用 XR-Harness 验证机器人任务调度和结果判断，复用 HexaShell 的几何、FR3 运动学与灵巧手仿真工具。当前仿真主任务为 **抓取三色方块并按红、绿、蓝从左到右排序**，第二项为双罐入盒。真机抓瓶保留为后续路线。

**[当前分支 · 抓空恢复试验](experiments/grasp-recovery/README.md)**　固定 π0.5，先用历史轨迹检查是否会打断自救，再对照一次局部恢复能否救回整局。旧轨迹的监测与自然交接已验收，四对正式仿真已开始。[逐对进度](experiments/grasp-recovery/results.md)整局结果与 Phase 2 四组对照分开计分。

**从 [分类抓取实验单](docs/SORTING.md) 开始。** 默认 B01，RoboTwin 的 `blocks_ranking_rgb / demo_randomized / 100000`。先验证初态、关节和末端动作，再用 XR Brain 跑完整任务。

**[Phase 1 末轮验收](docs/reports/phase1-acceptance-20261229.md)**　B01 连续执行 3 个动作，9 张回执图像逐张匹配。C01 在派发前因参数不兼容中止。本轮两局均未达标，独立运动中断验证通过。[旧 B02](docs/NEXT_RUN.md) 缺少停止终态，仍保留 HOLD，禁止重发或清除 STOP。

**[仿真连续运行与中断排查](docs/SORTING.md#连续运行一局)**　已配置的仿真机可用 `python lab.py robotwin --case B01 --sim-write --continuous` 一次完成关节、抬升检查并启动新局。当前会话授权与指令提交在 XR Brain 中完成。只读进度见 `sim_watch.py`。

**[Phase 2 · 四组模型对照](experiments/phase2/README.md)**　在相同初态下交叉比较 GPT / RUA-R1 决策与 π0.5 / Ora 执行。GPT → π0.5 在 B01 三色排序和 C01 双罐入盒开发局中均自主达标。B01 的旧中断记录单独保留。四组正式样本为 0，首批计划为 B01、C01 共 8 局。[闭环结果与审计](experiments/phase2/brain-loop.md)

**[B01 抓空后的连续仿真](experiments/phase2/finish-recovery.md)**　三种指令都跑到 1,200 行，均未达标。任务原文分支重新开爪、抓起并放稳了蓝块。第 640 行单独改用历史成功局的放置指令后，第 672 行绿蓝前后差从 30.812 mm 缩到 30.470 mm，仍未满足小于 30 mm 的要求。

在同一 B01 放置过程中，第 648 行用原文重新预测一次，绿蓝前后差从 30.812 mm 缩到 30.218 mm。重规划组在第 666 行释放蓝块，最终仍超限 0.218 mm。[落桌前重观测的结果与图表](experiments/phase2/placement-feedback.md)

**[无工具决策与抓空回放](experiments/phase2/tool-free.md)**　GPT 与 RUA-R1 各 4/4 次返回合规 JSON。物体离桌后只有 GPT 停止。B01 抓空后两条指令分别推进 32 行，左夹爪均未重新张开。[三种指令的抓空与放置对照](experiments/phase2/recovery.md)

**[语言选物与纯策略对照](experiments/phase2/language-controls.md)**　纯 π0.5 在 B01 第 457 行达标，C01 跑满 800 行未达标。冻结动作回放复现了双罐和盒子在第 207 行突移。两项各一个初态，已完成起始选物与途中改令对照。

**当前可跑**　CPU 自检、RoboTwin 模拟设备启动器、DexJoCo-X 环境自检、旧部署只读盘点。配置好私有 core、模型路由、仿真环境和权重的实验机还可运行 XR Brain → π0.5 的外部调度仿真。平台自带 VLA 网关的适配和停止交接仍待核验。[接入条件](experiments/phase2/preflight.md)

## 在另一台 Linux 电脑开始

```bash
git clone https://github.com/os-till-go/xr-wuji-lab.git
cd xr-wuji-lab
git submodule update --init --depth 1
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python lab.py check
python lab.py cases
python motion_probe.py lift --case B01 --dry-run
python -m unittest discover -s tests -v
```

带 `--dry-run` 的命令仅显示任务参数，不启动模拟器。最后一条命令运行 CPU 测试。仅初始化两个一级子模块。如果服务器禁止按提交浅拉取，重试 `git submodule update --init`。GitHub 的 Download ZIP 不含子模块。已带两套源码和 Git 记录的离线包可以直接从创建虚拟环境开始。

成功时会看到 `mock+offline`、非空 PNG、`pose_check: pass` 和 FR3 数值解误差。它们验证本机接口和数学运算。没有运行物理抓取。

| 要做的事 | 入口 |
|---|---|
| 启动 XR 与 RoboTwin，或复现灵巧手仿真 | [仿真操作说明](docs/SIMULATION.md) |
| 在旧机器查找训练和部署资产 | [交接清单及现场 Codex 指令](docs/HANDOFF.md) |
| 查看后续真机抓瓶路线 | [XR-Harness × π0.5 公开方案](docs/PLAN.md) |
| 记录单次实验 | [CSV 空表](docs/runs.csv)，复制到本地 runs/ 后填写 |

## 模块与版本

| 上游模块 | 本仓库的用法 |
|---|---|
| [XR-Harness · 4156958d](https://github.com/X-Square-Robot/xr-harness/tree/4156958d06ce5a6acf6c74662d5933430df7d534) | `vendor/xr-harness`，RAP 模拟设备、RoboTwin、Brain 和 Cerebellum |
| [HexaShell · 56444f0e](https://github.com/HexaFuture/HexaShell/tree/56444f0e59a9412d17a964624063c5040d7b53c6) | `vendor/HexaShell`，使用原始包结构以保留相对导入、URDF 和仿真环境脚本 |

`lab.py check` 直接使用 XR 的 RAP 客户端、模拟后端和姿态转换，对照 HexaShell 的 `geometry.py`，再调用 `real/franka/arm.py` 与 `planner.py`。视觉参考在 `hexashell/vision/`，灵巧手仿真在 `hexashell/benches/dexjoco_x/`。标准 FR3 夹爪的工具中心与碰撞模型不能直接用于 Wuji。

两套上游均以固定提交引用，遵循各自的 LICENSE、NOTICE 及第三方声明。模型、数据集与模拟器资产按各自条款另行准备。不要提交本地配置、模型密钥、训练权重、设备标识、现场日志或录像。
