# 语言指令能否改变抓取目标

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

B01 可先独立运行 `run_fixed_pi05 "$B_REF" "$B_RESET" b01-task task 38`，用 review_run 的 --run 和 --out 单独复核。待同一路由恢复且 B01 新局完整结束后，再匹配 38 块上限对照。核验相同初态、设备、动作预算和首块预处理图像。历史日志无法自动保证线程数、依赖和硬件一致，现场需留存环境。单个初态不估算成功率。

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
