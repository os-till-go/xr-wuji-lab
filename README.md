# XR Wuji Lab

用 XR-Harness 验证机器人任务调度和结果判断，复用 HexaShell 的几何、FR3 运动学与灵巧手仿真工具。当前仿真主任务为 **抓取三色方块并按红、绿、蓝从左到右排序**，第二项为双罐入盒。真机抓瓶保留为后续路线。

**从 [分类抓取实验单](docs/SORTING.md) 开始。** 默认 B01，RoboTwin 的 `blocks_ranking_rgb / demo_randomized / 100000`。先验证初态、关节和末端动作，再用 XR Brain 跑完整任务。

**[Phase 1 末轮验收](docs/reports/phase1-acceptance-20261229.md)**　B01 连续执行 3 个动作，9 张回执图像逐张匹配。C01 在派发前因参数不兼容中止。本轮两局均未达标，独立运动中断验证通过。[旧 B02](docs/NEXT_RUN.md) 缺少停止终态，仍保留 HOLD，禁止重发或清除 STOP。

**[仿真连续运行与中断排查](docs/SORTING.md#连续运行一局)**　已配置的仿真机可用 `python lab.py robotwin --case B01 --sim-write --continuous` 一次完成关节、抬升检查并启动新局。当前会话授权与指令提交在 XR Brain 中完成。只读进度见 `sim_watch.py`。

**[Phase 2 · 四组模型对照](experiments/phase2/README.md)**　在相同初态下交叉比较 GPT / RUA-R1 决策与 π0.5 / Ora 执行。先核验接入，再做 B01、C01 共 8 局。其余组合按结果选做。[离线预检](experiments/phase2/preflight.md)发现 XR 模板的关节控制与夹爪反馈不兼容。[原生 π0.5 接入实验](experiments/phase2/robotwin-pi05.md)单独核对 RoboTwin 输入、策略动作与原生裁判。正式局尚未开始。

**当前可跑**　CPU 自检、RoboTwin 模拟设备启动器、DexJoCo-X 环境自检、旧部署只读盘点。两个模拟器需要各自的环境和资产。仓库没有内置抓瓶权重、真机控制入口或已打通的 XR→π0.5 执行器。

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
