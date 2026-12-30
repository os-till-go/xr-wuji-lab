# Phase 2 · RoboTwin 原生 π0.5 接入实验

后续已在[共同无工具预设](tool-free.md)下重测四帧，并从抓空状态分别执行两条新指令。以下保留此前版本的实验记录。

2026-12-29，开发验证。只用独立仿真副本。原 B02 保留 HOLD。这里没有调用 GPT 或 RUA-R1，四组计分样本仍为 0。

## 为什么另选权重

| 来源 | 实际接口和证据 | 决定 |
|---|---|---|
| 实验机 Franka + Wuji | 部署说明中的 Joint ODE 基于 π0.5。三相机，左右各 7 臂关节和 20 手关节，30 Hz，25 × 54 绝对关节目标。部署说明指向 15,000 步。现场另核对 10,000、12,500、17,500 与独立 50,000 步文件。五份 joint_ode_config.json 均为 pi05_bimanual_joint_ode_v1，pi05=true，action_dim=54，action_horizon=25。五份统计的 state、actions 均为 54 维。另有非该部署包的双臂 2,500、7,500 步 54 维模型和[前次盘点](preflight.md)的 27 维单臂配置 | 保留现有部署。没有依据把手部 20 维和第 7 轴压成单个夹爪量 |
| [motus-robotics/pi0.5_robotwin2](https://huggingface.co/motus-robotics/pi0.5_robotwin2/tree/effc6e1a99bd4d0edf9447e8ba313def67649cfe) | 模型卡声明 RoboTwin 2.0 共 50 个任务，clean 和 randomized 合训。未逐项列出训练任务。三路 RGB，Aloha，horizon 32，adapt_to_pi 和 use_delta_joint_actions 均开启，统计含双臂 14 维状态及动作 | 用于仿真接入。仅取 safetensors 与配套统计。模型卡未单列许可证，不在仓库分发权重 |
| [RLinf/RUA-R1](https://huggingface.co/RLinf/RUA-R1/tree/8451de50624d8e4dfa6b16a73379be9ee3a25fb3) | [论文](https://arxiv.org/abs/2612.41437)关联的最终版本。Qwen3_5ForConditionalGeneration，18 片 BF16 权重共 54,713,605,792 字节。仅权重就超过两张 24 GiB 卡的总显存。官方使用 [RUA-Harness](https://github.com/RLinf/RLinf/tree/reproduce/rua-r1)，推荐 128k 上下文 | 等待合适推理资源或已部署服务。接入时只给上层指令与反馈工具，禁用 RPent 直控。没有将其他模型或低精度版替入 R 组 |
| [Amazon-FAR/Ora-FP8](https://huggingface.co/Amazon-FAR/Ora-FP8/tree/cc37182a6e944782cbc5cf7ae8285c9306c48510) | [官方仿真](https://github.com/amazon-far/Ora)用双臂 YAM，30 Hz。action_config.json 声明 direct_action_v1，5 步重规划，输出 5 行。校验 norm_stats.json 与声明的 SHA-256 一致，唯一键 xdof_bimanual_chunk_rel_eef_rot6d_measured_anchor，状态和动作各 20 维 | 还需验证末端相对位姿的坐标系、旋转表示、夹爪标定、时序和 IK。不能把 20 维直接当关节目标，O 暂未接通 |

## 复位与观测

使用固定 XR worker 的 Env 和同一 demo_randomized 配置，在私有进程中读取原生 get_obs。B01、C01 的 seed 都是 100000。逐侧比较第 0 步关节、夹爪开度和 TCP，并按 sim_episode.rgb_digest 的格式核对三路 RGB。两项均与各自第一阶段 reference.json 完全一致。物体位姿从本轮开始独立记录，旧 reference.json 不含这一项。

原生 joint_action.vector 是左六关节、左夹爪、右六关节、右夹爪。机器人 getter 读取关节 drive target 和缓存的夹爪命令。两次复位的关节目标全为 0，两个夹爪命令均为 1。XR 实测夹爪约为 0.983057，关节也存在微小偏差。策略保留原生输入，实测值单独用来核验动作效果。保留相机语义，head、left、right 分别送入 cam_high、cam_left_wrist、cam_right_wrist，HWC 转 CHW。每次送入策略的三图和状态来自同一次 get_obs。

## 固定版本与变换核对

使用 [OpenPI c23745b](https://github.com/Physical-Intelligence/openpi/tree/c23745b5ad24e98f66967ea795a07b2588ed6c79) 的 Python 3.11 环境，torch 2.7.1、transformers 4.53.2、jax 0.5.3。共享环境缺少 OpenPI 的 SigLIP 替换文件。把 transformers 包复制到私有目录，再将该提交的 src/openpi/models_pytorch/transformers_replace 覆盖到副本，只有策略子进程加载副本。未改共享包。

1. 从 RoboTwin policy/pi05 的 deploy_policy.encode_obs 和 PI0.update_observation_window 复核视角与输入顺序。对两份复位帧分别提供任务原文与两条不同子目标。通过 OpenPI 预处理后逐数组比较，6 次均相同。B01 的有效 token 数为 87、70、70，C01 为 93、73、72，均小于 200。
2. LeRobotAlohaDataConfig 使用分位数归一化、关节增量、绝对夹爪和 Aloha 轴向变换。OpenPI 把三图缩放补边至 224 × 224，状态嵌入文本后再补齐模型维度。输出由配套的 Unnormalize、AbsoluteActions 与 AlohaOutputs 恢复双臂 14 维，不能省略这些步骤。用左右不同的合成动作做 32 行编码和解码，最大绝对误差 5.56 × 10⁻¹⁶ 以内。
3. RoboTwin 用 Python 3.10。当前现场的 envs/_base_task.py 文件 SHA-256 为 `096b8c13f6f52f85197027b69ba2bc136eed2e2ba6871fed957463cdb0e724a3`，envs/robot/robot.py 为 `2831140ab7bd6c9abdbd8aa0db34050d823f8d35de86f95525a12db7d2511bba`。用 take_action(action_type="qpos")，两侧各走 TOPP。每行可能包含多个 4 ms 物理步，不能按 XR 模板的 25 Hz 插值推算步数。

## 复现步骤

在已初始化本仓库固定子模块的根目录运行。设置 ROBOTWIN_ROOT、ROBOTWIN_PYTHON、OPENPI_PYTHON、OPENPI_DATA_HOME、OPENPI_OVERLAY 为本机绝对路径。OPENPI_DATA_HOME 下需有 big_vision/paligemma_tokenizer.model。若 OpenPI 环境已完成官方替换，省略 OPENPI_OVERLAY。CHECKPOINT 是私有目录，其中仅需要上述模型的 model.safetensors 和从 assets/pi0.5_clean_randomize_joint_training 取出的 norm_stats.json。三个文件均按 [pi05_policy.py](pi05_policy.py) 固定摘要核对。

下例的 B_REF、C_REF 指向已通过[预检](preflight.md)的两份 reference.json。选用有资源余量的仿真卡，设置 CUDA_VISIBLE_DEVICES。每次复现使用新目录。仿真器和策略使用不同 Python，离线推理默认走 CPU。

```bash
set -eu
umask 077
mkdir -p runs
OUT=$(mktemp -d "$PWD/runs/pi05-XXXXXXXX")
export HF_HUB_OFFLINE=1 JAX_PLATFORMS=cpu PYTHONDONTWRITEBYTECODE=1
export OMP_NUM_THREADS=6 MKL_NUM_THREADS=6 OPENBLAS_NUM_THREADS=1
for c in B01 C01; do
    ref="$B_REF"
    if [ "$c" = C01 ]; then ref="$C_REF"; fi
    "$ROBOTWIN_PYTHON" -m experiments.phase2.robotwin_probe \
        --reference "$ref" --out "$OUT/reset-$c"
done
CUDA_VISIBLE_DEVICES="" PYTHONPATH="${OPENPI_OVERLAY:-}" "$OPENPI_PYTHON" \
    -m experiments.phase2.pi05_policy --checkpoint "$CHECKPOINT" \
    --replay "$OUT/reset-B01" "$OUT/reset-C01" --out "$OUT/replay"
```

同一复位帧、同一种子 42，按原文、子目标 A、子目标 B、子目标 A 的顺序推理。B01 两条子目标分别要求拿红块、蓝块，C01 分别要求拿印有标签的饮料罐、可乐罐。对比实际输入 token 和解码动作。改令差异大于重复差异仅说明策略对文本有反应，是否按语义抓取要单独判定。

以下命令单独复位，先逐项比较三图、实测值、关节目标和三件物体位姿，然后才允许仿真动作。每个子目标只执行一个动作块，第二次使用第一块后的新观测。模型种子分别为 42、43。逐行保存原生规划、动作与裁判，夹爪按 RoboTwin 自身逻辑限幅。需要提前停止时在对应 probe 目录创建 STOP。当前行可能执行完毕，下一行前停止派发。此处没有 XR 平台的在途 Stop 或网关交接。

```bash
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4
for c in B01 C01; do
    ref="$B_REF"
    if [ "$c" = C01 ]; then ref="$C_REF"; fi
    "$ROBOTWIN_PYTHON" -m experiments.phase2.robotwin_probe --sim-write \
        --reference "$ref" --reset "$OUT/reset-$c" --checkpoint "$CHECKPOINT" \
        --out "$OUT/probe-$c"
done
```

## 同帧改令结果

已校验 7,473,091,464 字节的完整权重、分位数统计和分词器摘要。使用 CPU 低优先级推理，6 个线程，禁用 torch.compile，保留原版 10 步采样。共返回 8 个有效的 32 × 14 动作块。每次耗时从读取输入到解码结束，不含模型加载。

| 初态 | 同一指令重复的最大绝对差 | 改令后最大关节差 | 改令后最大夹爪差 | 每块用时 |
|---|---:|---:|---:|---:|
| B01 | 0 | 0.239806 rad | 0.001977 | 2.50–2.69 s |
| C01 | 0 | 0.015423 rad | 0.001248 | 2.53–2.67 s |

每项的四次输入在预处理后三图摘要一致。A 和 B 的 token 摘要不同，第二次 A 恢复到第一次 A 的摘要和全部动作值。C01 也存在可重复的变化，幅度较小。此处没有证明策略会选对罐子。原始夹爪输出最大为 1.004756，超出归一化上界。保留原始预测，仿真使用原生 set_gripper 内部的 [0, 1] 限幅。不可直接发送到真机。

## 仿真闭环与局限

两次新复位分别与本轮首次采集的三图、物体位姿、实测关节与原生策略输入逐项一致。仿真用共享 4090，策略用 CPU 4 线程，单次只启动一个仿真实例。两个子目标由脚本给定，环境保留原题和原生裁判。每个子目标执行一个 32 行块，第二块用更新后的三图和关节目标。逐行核对下发值与该块预测，检查每次 scene.step 都有同序号的 check_success。两侧 TOPP 规划全部通过。

| 开发记录 | 物理步，第一块 / 累计 | 仿真时长 | 第一块后到第二块后，左右 TCP 各自位移 | 原生达标 |
|---|---:|---:|---:|---|
| probe1-B01 | 3,962 / 5,450 | 21.800 s | 80.7 / 0.9 mm | 否 |
| probe1-C01 | 3,509 / 5,218 | 20.872 s | 89.6 / 87.8 mm | 否 |

两项均在 64 行诊断上限停止，远早于原生步限。每次回读的三路 RGB 均有变化。B01 和 C01 分别有 57 和 47 行至少一个夹爪预测略超 [0, 1]。B01 末帧左夹爪命令为 0，实测开度仍约 0.343，再次说明两种信号必须分开。两条记录都没有完整视频，保留复位与块边界图像、原始请求和预测、逐行动作与裁判轨迹。

**传令有效，按语义切换目标仍未证实。** B01 由红改蓝后，左 TCP 到红块中心的距离从 101.4 mm 缩至 21.6 mm，到蓝块中心仍有 153.5 mm。红块高度只变化约 0.34 mm。C01 末帧两罐相对初态分别升高约 24.9 mm、11.7 mm。不能据此推断抓稳或入盒。

### 固定线程数再比较

初次离线回放用 6 线程，仿真进程用 4 线程。首块的输入图像、token 和噪声相同，最大关节差却分别有 0.004907 和 0.008525 rad。将独立回放也固定成 4 线程后，四个实际动作块均逐值复现。此后配对要固定设备、精度、线程数、软件版本与噪声。仅此观测不足以确定漂移的唯一原因。

另用第 32 行后的相同观测和种子 43，按第二指令、第一指令、第二指令回放。与实际第二块比较，重复时最大差为 0，换回第一指令时结果如下。

| 初态 | 最大关节差 | 最大夹爪差 |
|---|---:|---:|
| B01 | 0.057167 rad | 0.088851 |
| C01 | 0.005764 rad | 0.003762 |

```bash
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1
CUDA_VISIBLE_DEVICES="" PYTHONPATH="${OPENPI_OVERLAY:-}" "$OPENPI_PYTHON" \
    -m experiments.phase2.pi05_policy --checkpoint "$CHECKPOINT" \
    --compare "$OUT/probe-B01" "$OUT/probe-C01" --out "$OUT/compare"
```

### 停止与证据

独立 stop-B01 从相同复位起跑，外部观察进程在第 6 行回执落盘后向该实例目录写入 STOP。最终仍为 6 行、466 个物理步、1.864 s，没有第二次推理请求。策略进程正常退出。停止后再次读取的状态与末帧相同。两次 64 行开发验证和停止探针均已退出，未操作其他任务。这里验证到原生动作行之间的停止，仍需验证 XR 控制权交接与行内中断。

实验机私有目录保留 65 份证据，已逐文件复验。evidence.sha256 清单本身的 SHA-256 为 `c7ccf93c46792629c34885d7e5c418f95183662d265bc9001a2dd0e868d1895d`。本仓库只提交代码与汇总。两端 CPU 测试各 121 项。

## 改令与保持原指令的仿真对照

[paired_replay.py](paired_replay.py) 复用上面的原始动作和同帧回放结果，不加载模型。B01 检查从红块改为蓝块，和继续拿红块相比，末端是否更接近蓝块。C01 同理。每项各比较一个初态，两项实测见下表。

沿用上面的变量和固定环境。在实验机私有目录选择同一轮的两份证据。按上面的命令生成时可直接使用下列路径。若原始目录名为 `probe1-B01`，将 `PROBE` 改成实际路径，`COMPARE` 指向含 `prediction-1-1.json` 的对应目录。第一条命令仅检查输入，核对两块原始回执、64 行实际派发、同帧预测的种子、动作摘要、设备、图片和 token。

```bash
set -eu
umask 077
PROBE="$OUT/probe-B01"
COMPARE="$OUT/compare/$(basename "$PROBE")"
"$ROBOTWIN_PYTHON" -m experiments.phase2.paired_replay \
    --reference "$B_REF" --probe "$PROBE" --comparison "$COMPARE"
```

确认仿真卡空闲后运行下列命令。输出目录必须是新路径。C01 换用对应的 PROBE、COMPARE、C_REF 和新输出目录。

```bash
"$ROBOTWIN_PYTHON" -m experiments.phase2.paired_replay \
    --reference "$B_REF" --probe "$PROBE" --comparison "$COMPARE" \
    --sim-write --out "$OUT/pair-B01"
```

- `switch` 先复现原有两块。复位、第 32 行和末帧都要与原试验一致，核对三路 RGB 摘要、关节目标、实测状态、物体位姿、物理步和裁判。
- `hold` 再独立复位，执行相同前 32 行，通过同样的分叉点核验后，回放种子 43 下维持首条指令的预测。两支均保留原题和原生裁判，各自最多 64 行，串行执行。
- 在输出根目录创建 `STOP` 可停止整对实验。当前动作行可能执行完毕。合计 1,200 秒限时在行间检查。中断或复现不一致时不出 `pair.json`，保留已有分支日志供定位。

读 `pair.json` 时先根据场景核对物体编号。对每个物体，`fork`、`switch`、`hold` 记录分叉时和两个末帧的左右 TCP 到物体中心距离、物体高度，单位均为毫米。`switch_minus_hold` 是改令组减去保持组。比如蓝块的 `left_mm` 为负，说明改令后左手末端相对对照更接近蓝块。再看红块距离、两只手、物体高度和画面，排除整体靠近。两个末帧的物理时长可能不同。单次距离差无法证明抓稳、完成分类或 XR 在线换令成功。物体真值只用于离线诊断。

### 同帧对照实测

2026-12-29，B01、C01 各独立复位两次。两组的复位和第 32 行分叉点均匹配原始试验，改令组第 64 行也逐项复现。下表列第 64 行末帧的距离，四个分支的原生裁判均未达标。

| 初态与测量 | 改令 | 维持 | 改令减维持 |
|---|---:|---:|---:|
| B01 左 TCP 到蓝块 | 153.54 mm | 169.70 mm | −16.16 mm |
| B01 左 TCP 到红块 | 21.60 mm | 21.64 mm | −0.03 mm |
| C01 左 TCP 到左罐 | 171.95 mm | 62.84 mm | +109.11 mm |
| C01 右 TCP 到右罐 | 70.25 mm | 72.94 mm | −2.69 mm |

B01 改令与维持组分别推进 5,450、5,446 物理步。改令后左手更接近蓝块，但两组末端都离红块最近，蓝块高度一致。C01 两组分别推进 5,218、5,219 步。改为拿可乐罐后，左罐中心高度比维持组低 19.09 mm，右罐高 7.13 mm。两组盒子高度一致。物体和手都会移动，距离变化不能单独证明策略按文字选中了目标。这两对回放只用于诊断，四组正式样本仍为 0。

## XR 推理中断与网关交接 · 2026-12-30

用固定 XR 的 `infer_action_chunk` 和内置 WebSocket 传输，分别回放 B01 和 C01 第 32 行后的同一观测。此处从原生 get_obs 的 14 维向量提取关节与夹爪命令状态，直接使用三张原图。私有回环服务端逐项核对送达的 float32 状态、RGB 数组和指令，返回已验证的冻结预测。每项独占一套临时 XR 网关和 CPU 测试设备，期间没有给设备发送动作。

| 场景 | 默认返回行数 | 收到请求至客户端报告取消 | 改令后返回行数 | 网关释放 |
|---|---:|---:|---:|---|
| B01 | 31 | 10.88 ms | 32 | 两端 Stop 匹配 |
| C01 | 31 | 10.43 ms | 32 | 两端 Stop 匹配 |

首个请求重复原指令，客户端默认的 `skip_first_step=True` 丢弃了首行，保留行与原始第 2 至 32 行相符。第二个请求在服务端收到观测、尚未发送预测时触发客户端取消。第三次用独立连接发送新指令，显式设置 `skip_first_step=False`。对照原始预测，转为 float32、夹爪限幅到 [0,1] 后全部 32 行逐值一致。

三次连接均已关闭。控制权释放时，平台和 RAP 各记录一条对应的成功 Stop 终态，网关恢复空闲。两项物理步均为 0。此处的取消耗时只覆盖本地推理等待。原生 RAP 模板协商、已下发动作的行内停止、正在运行的模型计算是否退出，仍需分别核验。

用上文的 PROBE、COMPARE 和 REF 路径运行，OUT 指向全新目录。平台 Python 需具备 websockets、msgpack、PyYAML 与本项目依赖。两项使用不同输出目录。

```bash
"$XR_PLATFORM_PYTHON" -m experiments.phase2.vla_preempt \
    --reference "$REF" --probe "$PROBE" --comparison "$COMPARE" --out "$OUT"
```

## 下一步

[XR Brain 闭环开发局](brain-loop.md)已接通上层指令与反馈。下一步在平台 VLA 网关核验在途停止、控制权释放和 Watcher。已给两个上层决策模型[回放相同观测](decision-probes.md)，RUA-R1 四次请求技能，尚未产生可交给策略的指令。Ora 需要共同本体的标定与动作适配。如果只能可靠执行整局指令，按[主方案](README.md)调整共同接口再计分。原计划 40 行继续保留 planned。
