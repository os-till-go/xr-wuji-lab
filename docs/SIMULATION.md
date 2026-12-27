# 在仿真电脑启动

先跑根目录 README 的 CPU 自检。建议使用 Linux、Git 和隔离的 Python 环境。RoboTwin 路线测 XR 平台和执行反馈，DexJoCo-X 路线测 Franka Panda + Wuji 灵巧手。它们的任务、控制器和评分不同，跨平台不比较成功率。两者都不是 FR3 抓瓶真机复现。

## 路线 A · XR + RoboTwin 2.0

路径预算兼容、模型工具回环和逐动作回执见[单局复核](reports/xr-hammer-loop-20261227.md)。

沿用已有的 RoboTwin 2.0 checkout、资产和可用的模拟器 Python。RAP 在主环境启动，另用指定解释器启动 SAPIEN worker。仓库不分发 RoboTwin 资产。先在已建好的 CPU 环境中运行以下命令，将例子改为绝对路径。

```bash
source .venv/bin/activate
export ROBOTWIN_ROOT=/path/to/RoboTwin
export ROBOTWIN_PYTHON=/path/to/robotwin-env/bin/python
"$ROBOTWIN_PYTHON" -c 'import sapien, cv2, yaml, numpy, mplib'
python lab.py robotwin --task beat_block_hammer --config demo_clean --seed 0 --dry-run
python lab.py robotwin --task beat_block_hammer --config demo_clean --seed 0
```

- 默认只读，固定本机回环地址 `127.0.0.1:50055`，启动时会载入场景，保留终端。浏览器访问 `http://127.0.0.1:50055/` 核对设备、前视和两个腕部画面。干跑仅检查目录及参数。
- 查找失败时先核对 `envs/_base_task.py`、任务文件、`task_config/*.yml`、资产和图形驱动，再看 `runs/*/worker.log`。上游 worker 默认 `mplib_RRT`，自定义资产位置可用 `ROBOTWIN_ASSETS_PATH`。
- 使用只含模拟器的独立 XR 站点，勿绑定真机、跟随端或遥操。第二个终端按以下命令准备完整工作台，需 Python 3.12+、Node.js 24.9+、pnpm 和原生构建工具。已有工作台可直接注册模拟设备。

```bash
cd vendor/xr-harness
./xr-harness verify
./xr-harness configure --config var/site.json
./xr-harness install --config var/site.json
./xr-harness doctor --config var/site.json
./xr-harness open --config var/site.json
```

在 System 0 注册上面的本地地址，确认名称为 `wuji-lab-sim`，核对 RAP 能力与画面。主机不同则通过受控连接转发本地端口，避免对公网暴露服务。配置和密钥只存本地。详情见 [XR 部署](../vendor/xr-harness/DEPLOY.md)。

确认读取正常后，在第一个终端 Ctrl+C 关闭只读实例，以相同参数追加 `--sim-write` 重新启动。检查平台重新发现的写权限，仅在该模拟实例上启用。选择已配置的视觉模型和大脑直控模式，先跑一局，按环境的真实任务指令和评分判定。第一轮不接真实 π0.5。启动 RAP 不会自动发出任务。记录任务、初态、模型、耗时、失败原因和环境判定。种子 0 用于联调，不能当成已经验收的评测初态。

## 路线 B · HexaShell + DexJoCo-X

已有环境时直接复用它的 env.sh 与 Python。没有环境时先查看上游 `scripts/setup/setup_dexjoco_x.sh` 的 Conda、网络及数据要求，在 vendor/HexaShell 下运行该脚本。默认可能下载数 GB 训练数据，仅做环境自检可选 `TRAINING=0`。数据和模型遵循上游使用条款。

```bash
# 从项目根目录运行。非默认环境请替换下面两个路径。
source vendor/HexaShell/.bench-data/dexjoco-x/env.sh
export DEX_PYTHON="$PWD/vendor/HexaShell/.venvs/bench-dexjoco-x/bin/python"
export MUJOCO_EGL_DEVICE_ID=0
.venv/bin/python lab.py dex --task hammer_nail
.venv/bin/python lab.py dex --task bimanual_photograph
.venv/bin/python lab.py dex --task bimanual_microwave_cook
```

这三个命令检查初态、相机、几何和保持步，输出到 runs/。要看模型操作，另按 [HexaShell 运行说明](../vendor/HexaShell/README.md#dexjoco-eval) 准备 Agent、模型网关及开发集。确认推理预算后再运行上游示例。

```bash
cd vendor/HexaShell
source config/env.sh
"$HEXASHELL_PYTHON" -m hexashell.benches.run --bench dexjoco_x \
  --task hammer_nail --seed 101165 --egl 0 --out ../../runs/dex-agent-01
```

若没有开发集、GPU 或模型服务，在实验记录标明未验证环节。先保留第一条可复现的成功或失败日志，再考虑批量跑分。XR 对 DexJoCo-X 的原生执行适配尚待开发。
