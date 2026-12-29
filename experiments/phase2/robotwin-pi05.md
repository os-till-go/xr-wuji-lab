# Phase 2 · RoboTwin 原生 π0.5 接入实验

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
for c in B01 C01; do
    ref="$B_REF"
    if [ "$c" = C01 ]; then ref="$C_REF"; fi
    "$ROBOTWIN_PYTHON" -m experiments.phase2.robotwin_probe --sim-write \
        --reference "$ref" --reset "$OUT/reset-$c" --checkpoint "$CHECKPOINT" \
        --out "$OUT/probe-$c"
done
```
