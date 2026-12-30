# 语言指令能否改变抓取目标

## 2026-12-30 实测

**B01 从复位起指定红块或蓝块，左手最终靠近了各自指定的方块。C01 还看不出可靠的单罐选择。** 两项各用一个初态，均属开发诊断。三色排序在两条路径上都成功，双罐入盒只有 GPT 调度局达标。双罐纯策略局出现了可复现的物体突移。四组正式试验仍为 0 局。

### 整局原文与 GPT 调度

| 任务 | π0.5 的指令来源 | 裁判结果 | 动作块 | 动作行 | 物理步 | 首帧到末帧 |
|---|---|---|---:|---:|---:|---:|
| B01 三色排序 | 重复原文 | 成功 | 15 | 457 | 31,622 | 142.0 s |
| B01 三色排序 | GPT 逐块决策 | 成功 | 15 | 460 | 31,816 | 268.0 s |
| C01 双罐入盒 | 重复原文 | 步限未达标 | 25 | 800 | 48,055 | 224.3 s |
| C01 双罐入盒 | GPT 逐块决策 | 成功 | 8 | 226 | 16,599 | 171.2 s |

两项均为 demo_randomized、seed 100000。复核复位三视角、关节、物体位姿、首块预处理图像和设备，逐行核验指令与动作，逐物理步核验裁判。沿用 π0.5 四线程 CPU 推理，每块最多 32 行，种子从 42 递增。B01 两局分用两张 4090 同时仿真，C01 用今早的纯策略记录配对上轮的 GPT 成功局。时间含模型加载和决策等待，受共享机器负载影响，不能将时间差全归于模型推理。

B01 额度恢复后从原初态开新会话，沿用 aws/gpt-6.2-astra。私有 core 首次启动使用 Node 20，缺少 getSystemErrorMessage 等接口，换用已有 Node 24.22.1 后通过空设备核验。新局 15 次 execute 和一次终帧 stop，48 张图核对一致。两组都仅在最后一个物理步成功。纯策略第 255 行左臂 TOPP 回退一次，GPT 局无规划回退。末帧左夹爪命令分别为 0.800、0.802，实测为 0.546、0.580。按原生裁判达标即停，未验证撤手后稳定性。上轮第 480 行中断的记录单独保留。[中断审计](brain-loop.md#b01-长局因决策服务额度中断)

### 起始选物与途中改令

| 复位起指令 | 第 32 行 | 第 64 行 |
|---|---|---|
| B01 拿红块 | 左 TCP 距红块 101.36 mm、蓝块 187.67 mm | 距红块 21.64 mm、蓝块 169.70 mm |
| B01 拿蓝块 | 左 TCP 距红块 122.58 mm、蓝块 205.34 mm | 距红块 179.92 mm、蓝块 24.53 mm |
| C01 拿标签罐 | 左 TCP 距左罐 176.81 mm，右 TCP 距右罐 158.11 mm | 左罐中心升 44.04 mm，画面可见倾倒。右罐升 4.59 mm |
| C01 拿可乐罐 | 左 TCP 距左罐 175.93 mm，右 TCP 距右罐 155.42 mm | 左罐中心升 0.91 mm，右罐升 4.08 mm |

首块换令的最大关节预测差分别为 0.22236、0.01887 rad。B01 两支在第 32 行都更接近红块，到第 64 行才明显分开。若先拿红块，到第 32 行后才改为蓝块，第 64 行距蓝块仍有 153.54 mm。两项的 A 分支末帧都复现了前次维持指令的结果。B01 蓝块尚未抬升，C01 两支右手都接近可乐罐，单凭这些末帧无法认定稳定抓取。[前次改令实测](robotwin-pi05.md#同帧对照实测)

### C01 第 207 行的接触与突移

纯策略第 192 行末，左罐在盒内，右手携罐移到盒口。第 224 行末，两罐和盒子都已离开桌面。冻结原始动作后从复位重放到第 224 行，三视角、关节、物体位姿、规划与裁判全部复现。第 7 块共记录 1,784 个物理步，每步 4 ms。

以单步中心位移超过 10 mm 作为此次回放的定位条件。第 207 行第 15,801 物理步，左罐位移 16.80 mm。下一步右罐位移 20.11 mm、盒子位移 11.32 mm。现场有右夹爪与罐、两罐之间、罐与盒子的接触记录。第 209 行时右罐已移到桌外。两罐共享同一资产名，接触名无法区分具体罐体。这个轨迹足以定位突移，尚无法分清控制挤压与仿真求解器各自的影响。保留该局原生未达标结果。

用下面的命令复核。输入为固定指令局，块编号从 1 开始。省略 `--sim-write` 只审计原记录。仿真回放仅使用冻结动作，行间检查输出目录下的 STOP。所有边界帧和逐行记录匹配后，才输出该块的 `motion.json`。

```bash
"$ROBOTWIN_PYTHON" -m experiments.phase2.replay_motion \
  --run "$RUN/c01-task" --block 7 --sim-write --out "$RUN/c01-motion"
```

本轮与此前两次回放关联的原始数据留在实验机。新清单共 540 份文件，SHA-256 复验通过，清单摘要为 `d222ed7da18bfd0357c44e09997ccc593b6eed5324d19ae764979e3df3d9125b`。本机和实验机各通过 151 项测试，私有 core、仿真与策略进程均已退出。

### Ora ABC 接入条件

现场 4090 主机驱动为 570.169，报告最高 CUDA 12.8，安装的工具链为 12.4。固定版本的官方仿真方案要求 CUDA 13 驱动和工具链。本机未找到已配置的 ABC 仿真站或 Ora 服务。此项仍待具备条件的环境。[官方环境要求](https://github.com/amazon-far/Ora/blob/3b4afb595d9d7cfd4b77d87a8066e5eedafa77e6/docs/playground-quickstart.md#1-requirements)

## 设计与复现

这批实验只做开发诊断，不改四组计分表。先把三个问题分开。

| 问题 | 最小实验 | 先看什么 |
|---|---|---|
| 上层决策有增益吗 | C01 全程任务原文，对照已完成的 GPT → π0.5 | 同初态下是否达标、用多少动作和时间。两组都成功时先看成本 |
| π0.5 能从起点选对物体吗 | B01 初始红 / 初始蓝，C01 初始标签罐 / 初始可乐罐 | 首块两臂分别靠近谁，第二块实际带动了谁 |
| 已经开始抓取后能转向吗 | 将上一项与[第 32 行后改令的实测](robotwin-pi05.md#同帧对照实测)并看 | 首步能区分、途中不能区分时，优先检查起始姿态、接触和重规划时机 |

B01 之前改令后左手距蓝块缩短了 16.16 mm，距红块依然约 21.6 mm。只看这个结果无法分开语言理解、视觉定位、动作惯性和训练分布。Ora 把视觉语言推理和动作 token 放在同一序列中，值得做对照。即使新模型表现更好，也需要控制本体、训练数据和上下文等因素后，才能讨论动作表示的贡献。

## 1. 先复核已有两局，不请求模型

在仓库根目录操作。使用[上轮私有仿真环境](brain-loop.md#复现与审计)，指定 ROBOTWIN_PYTHON、OBJECTS 和原始会话目录 LONG_C、LONG_B。OBJECTS 是对应私有 core 的附件对象目录。不同 core 的对象目录需分别指定。已有证据留在原处，输出都用新目录。不要把包含图像、模型回答和私有路径的文件推到公开仓库。

```bash
set -eu
umask 077
mkdir -p runs
RUN=$(mktemp -d "$PWD/runs/language-XXXXXXXX")
export PYTHONDONTWRITEBYTECODE=1
"$ROBOTWIN_PYTHON" -m experiments.phase2.review_run \
  --run "$LONG_C" --chunks 25 --objects "$OBJECTS" --out "$RUN/c01-review"
"$ROBOTWIN_PYTHON" -m experiments.phase2.review_run \
  --run "$LONG_B" --chunks 38 --objects "$OBJECTS" --budget-interruption --out "$RUN/b01-prefix"
```

用采集时的 Pillow 版本核对图片。打开输出目录中的 `index.html` 逐块看三视角和刚执行的英文指令，`review.json` 保留逐块数值。这里仅有块边界照片，不能还原连续视频。C01 应有初态及 8 个执行末帧，最后为 226 行。B01 应有初态及 15 个执行末帧，第 16 次请求额度拒绝没有对应动作。重点看最后三块左手到蓝块的距离、夹爪开度和物体高度变化。中断局没有整局成功标签，不参与配对。

## 2. 同初态纯 π0.5

沿用[原生接入](robotwin-pi05.md#复现步骤)的 ROBOTWIN_ROOT、OPENPI_PYTHON、OPENPI_DATA_HOME、OPENPI_OVERLAY、CHECKPOINT 和对应 CUDA_VISIBLE_DEVICES。B_REF、C_REF 是两份 reference.json。B_RESET、C_RESET 是分别含 frame-0.json 的复位目录。以下用 Bash，承接上面的 RUN。没有原始 Brain 日志时可单独创建 RUN，只做固定指令实验。所有输入用绝对路径。

```bash
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1
export HF_HUB_OFFLINE=1 JAX_PLATFORMS=cpu
run_fixed_pi05() {
    local ref="$1" reset="$2" name="$3" mode="$4" count="$5"
    "$ROBOTWIN_PYTHON" -m experiments.phase2.robotwin_probe \
      --reference "$ref" --reset "$reset" --checkpoint "$CHECKPOINT" \
      --out "$RUN/$name" --device cpu --sim-write --fixed-prompt "$mode" --chunks "$count"
}
run_fixed_pi05 "$C_REF" "$C_RESET" c01-task task 25
"$ROBOTWIN_PYTHON" -m experiments.phase2.review_run --run "$RUN/c01-task" \
  --against "$LONG_C" --objects "$OBJECTS" --chunks 25 --out "$RUN/c01-vs-brain"
```

`task` 每块使用同一条评测原文，重新读取三图和 14 维状态。每块最多 32 行，种子从 42 逐块递增。沿用原生步限、裁判、行间 STOP 与 1,200 秒上限。每个新局在自己的目录创建 STOP 即可请求停止，外部中断或缺失回执不计分。固定指令与 --brain-site 互斥。不传两者仍是旧的两块脚本诊断。

B01 的新会话目录用 LONG_B_NEW 表示，LONG_B 仍指向旧中断局。使用 38 块上限对照，核验相同初态、设备、动作预算和首块预处理图像。历史日志无法自动保证线程数、依赖和硬件一致，现场需留存环境。单个初态不估算成功率。

```bash
run_fixed_pi05 "$B_REF" "$B_RESET" b01-task task 38
"$ROBOTWIN_PYTHON" -m experiments.phase2.review_run --run "$RUN/b01-task" \
  --against "$LONG_B_NEW" --objects "$OBJECTS" --chunks 38 --out "$RUN/b01-vs-brain"
```

## 3. 从一开始就指定不同目标

```bash
for mode in a b; do
    run_fixed_pi05 "$B_REF" "$B_RESET" "b01-$mode" "$mode" 2
    run_fixed_pi05 "$C_REF" "$C_RESET" "c01-$mode" "$mode" 2
done
for name in b01 c01; do
    "$ROBOTWIN_PYTHON" -m experiments.phase2.review_run \
      --run "$RUN/$name-a" --against "$RUN/$name-b" --out "$RUN/$name-targets"
done
```

两次独立复位，先 A 后 B 比较。A/B 的文本取自 [SUBGOALS](pi05_policy.py)。第 1 块仅换目标描述，严格比较同帧输出。第 2 块使用各自的新观测，已经包含环境反馈差异。差值为零也保留。输出的 `b_minus_a_mm` 只比较相同行数的边界。距离为负表示 B 分支更近，高度为正表示 B 分支更高。先对照图像核实物体编号，再看左右手与所有物体，物体真值只用于事后分析。动作不同、碰到物体、稳定抓住和完成任务要分列。块间接触过程无法从照片确定时记为未知。两块结束的 probe_limit 不计完整任务失败。

## 4. Ora 原生小实验

先验证官方 ABC 仿真中能否按名字选物，后续再做相同场景下的语言干预。与 RoboTwin 的初态、机械臂和任务裁判均不同。不要把本项填入 G-O、R-O 或与 π0.5 横比成功率。

使用 [Ora 固定版本](https://github.com/amazon-far/Ora/tree/3b4afb595d9d7cfd4b77d87a8066e5eedafa77e6) 和对应的 abc-rigor 子模块，按[官方 headless 文档](https://github.com/amazon-far/Ora/blob/3b4afb595d9d7cfd4b77d87a8066e5eedafa77e6/docs/workflows/evaluations.md#headless-abc-simulation)配置独立的 ABC 仿真站和模型服务。ORA_ROOT 指向该 checkout。使用同一台机器的私有仿真端口，默认模型 18371、仿真站 8800。脚本不装依赖、不启动服务、不连接真机。先做本地检查，再确认端口对应 ABC 仿真站后执行。

```bash
python -m experiments.phase2.ora_abc --root "$ORA_ROOT" --out "$RUN/ora-grab"
python -m experiments.phase2.ora_abc --root "$ORA_ROOT" --out "$RUN/ora-grab" --sim-write --record
python -m experiments.phase2.ora_abc --out "$RUN/ora-grab" --inspect
```

默认只选 `grab_specific_object_from_clutter` 的 seed 0。可用 --task 选择 `put_plastic_bottles_in_bin` 做官方入门验证或 `sort_lego_blocks` 做分类。更换任务或 seed 使用新目录，复核时传同样的参数。官方 suite 对基础设施错误可能尝试至多三次，检查 errors.jsonl，任务预算沿用官方定义。上下文耗尽 token_limit 按官方失败处理，服务错误记为未知。调试日志使用最后上报的累计文本和动作 token，缺失时不能推断输出数量。记录实际模型版本、精度和推理后端，脚本核对代码提交和结果，无法认证远端加载的权重。保留 MCAP 和原始报告在实验机上。
