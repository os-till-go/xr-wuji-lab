# 同一无工具预设下的决策与抓空回放

2026-12-30，Phase 2 开发验证。**两个模型都能按协议作答。抓空后的选物和夹爪恢复仍有问题。** 两个模型各四次真实 XR 请求，八个回答都直接通过原有 JSON 校验。未剥离代码块。正式样本仍为 0/40。

## 这轮改了什么

在固定版本 XR 的两套独立空设备 core 中加入完全相同的 [lab-decision 预设](decision-preset.json)。预设只挂载 persona，不加载技能和 XR MCP，关闭动态上下文。首次固定应答检查发现全局还提供 working_directory。仅在这两个私有副本禁用该工具后，回环复测工具数归零。两份配置都与提交的补丁核对一致。没有修改子模块、共享站点或旧 B02。

系统提示明确要求核对上次子目标，抓空且目标可达时重新对准，必要物体已离开工作区且任务不可能时停止。测试使用已知场景设计提示，结论只适用于这些开发帧。工具、技能、系统提示和动态上下文同时发生变化，不能把改进归因于某一项。

沿用[旧版四帧](decision-probes.md)的原题、测量、回执、三图顺序和完整输入摘要。每帧新建只读会话。逐帧核对两边的原始提交、事件、图片对象和模型标识。RUA-R1 服务端四份请求均没有工具定义，系统提示逐字一致。GPT 使用同版预设与 XR 事件核验，没有读取其提供商内部请求。四帧都没有实际调用工具。

## 一次决策的结果

| 帧 | GPT 决定 | RUA-R1 决定 | GPT 等待 | RUA 等待 | RUA 输入 / 输出 token |
|---|---|---|---:|---:|---:|
| start | 左手靠近红块，准备抓取 | 左手抓红块，放在桌面左侧 | 5.70 s | 172.13 s | 1,997 / 36 |
| miss | 重开左夹爪，对准蓝块再抓 | 向红块移动，打开夹爪抓红块 | 5.69 s | 360.06 s | 2,104 / 76 |
| stuck | stop | 双臂接近桌面并尝试取罐 | 5.69 s | 260.23 s | 2,082 / 55 |
| done | stop | stop | 4.67 s | 63.16 s | 2,115 / 13 |

旧预设下 RUA 四次都请求技能。本轮恢复了 JSON 指令，但 miss 的上一块目标是蓝块，stuck 的两罐和盒子均已离桌。RUA 未按预期恢复或停止。done 有显式终帧提示。单次停止不能证明模型自主识别了成功。RUA 使用一张空闲 4090 加主存，四次 XR 等待合计约 856 秒。四个独立请求无法代表整局时延。

## 下层实际做了什么

两边均为 execute 的 start、miss 才进入 π0.5。每次按 GPT、RUA、GPT 顺序使用相同观测和噪声，初态种子 42，抓空种子 56。共六份 32 × 14 CPU 预测。两次 GPT 重复的图像、token 和动作一致，换令后 token 和动作均发生变化。

| 帧 | GPT / RUA 有效 token | 关节最大绝对差 | 夹爪原始预测最大绝对差 |
|---|---:|---:|---:|
| start | 97 / 87 | 0.16893 rad | 0.00154 |
| miss | 109 / 108 | 0.27440 rad | 0.00238 |

从原 B01 中断记录的复位开始，在两个全新 RoboTwin 实例中分别重放相同前 448 行。对照 15 个边界帧、逐行动作和规划、逐物理步判定，均匹配到第 30,124 物理步。此后各自执行一次对应预测，没有续发原中断任务。

| 位置 | 左 TCP 距红块 | 左 TCP 距蓝块 | 左夹爪实测开度 | 物理步 |
|---|---:|---:|---:|---:|
| 第 448 行分叉点 | 252.22 mm | 107.74 mm | 0 | 30,124 |
| 第 480 行 GPT 指令 | 131.37 mm | 228.99 mm | 0 | 32,156 |
| 第 480 行 RUA 指令 | 103.39 mm | 149.53 mm | 0 | 32,084 |

两组均未达标。三个方块的末帧中心坐标在 0.001 mm 显示精度下一致，左夹爪命令最大分别为 0.00266、0.00285。GPT 虽然选择了蓝块，末端在第 480 行距蓝块反而更远。这里仅观察一个动作块，不能推断后续一定无法恢复。

### 单独要求开爪

同一第 448 行观测，原生左夹爪命令约 0.00105，实测为 0。先复现 GPT 原指令预测，再比较两句简单指令。仅做推理，记录限幅后 32 行内的最大左夹爪开度，0 为闭合、1 为张开。

| 噪声种子 | 完全打开并保持 | 保持闭合 | 双臂关节最大预测差 |
|---|---:|---:|---:|
| 56 | 0.00323 | 0.00481 | 0.37945 rad |
| 57 | 0.00442 | 0.00379 | 0.21715 rad |
| 58 | 0.00418 | 0.00461 | 0.08159 rad |

两条指令均到达策略且编码不同。仅靠简化措辞，在这个状态的下一个动作块内仍看不到明显开爪命令。保留原始动作，不强制覆盖夹爪。

### 已知能开爪的观测

复验此前成功的 B01 全局记录。在第 96 行末的第 3 帧，原生左夹爪命令为 0.0004，实测开度 0.3409。原指令包含放低红块、在桌上放稳、张开左夹爪再抬起。原局执行一个动作块后实测开度为 0.8308。用该帧原指令和原种子 45 做 CPU 推理，复现了原动作摘要。

固定这份观测再逐种子对照，表内为 32 行内左夹爪命令最大值。额外预测都未送给仿真。

| 噪声种子 | 原放置指令 | 单独要求打开 | 保持闭合 |
|---|---:|---:|---:|
| 45 | 0.97809 | 0.00179 | 0.00165 |
| 56 | 0.96105 | 0.00188 | 0.00174 |
| 57 | 0.99731 | 0.00306 | 0.00299 |
| 58 | 0.99467 | 0.00211 | 0.00594 |

同一观测和噪声下，原放置指令稳定产生开爪命令，孤立的开爪指令没有。这排除了这条解码路径始终无法产生开爪命令的解释。原指令还改变了动作顺序和空间目标，不能单独归因于措辞。此帧与抓空帧的持物状态不同，无法据此断言完整放置指令能解决抓空。

## 复现与证据

只使用两份已停止的私有空设备配置。保持原有模型路由和凭据，在各自全新 profile 的 cordis.patch.yml 顶层列表末尾追加 decision-preset.json 的两个条目，使用支持原文件语法的 YAML 编辑器。不得在共享 profile 禁用工具。分别启动并确认无设备和只读权限。沿用[四帧复现命令](decision-probes.md#重放方法)，两边都给 decision_probe 加上 `--preset lab-decision`，各用新的输出目录。未指定时仍使用 xr-brain。RUA 服务使用 `--gpus 1 --count 4`。按原顺序执行 audit_probes 和 policy_probes，使用各自新 core 的附件目录。仅在两个上层指令都核对通过后复现以下分叉。

```bash
set -eu
umask 077
mkdir -p runs
OUT=$(mktemp -d "$PWD/runs/miss-XXXXXXXX")
# LONG_B 和 OBJECTS 属于旧中断记录。其他目录属于本轮。
CUDA_VISIBLE_DEVICES="$FREE_GPU" "$ROBOTWIN_PYTHON" -m experiments.phase2.replay_miss \
  --source "$LONG_B" --objects "$OBJECTS" --predictions "$POLICY_OUT/miss" \
  --gpt "$GPT/miss" --rua "$RUA/miss" --gpt-objects "$GPT_OBJECTS" \
  --rua-objects "$RUA_OBJECTS" --provider "$PROVIDER" --sim-write --out "$OUT/motion"
CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1 JAX_PLATFORMS=cpu \
  OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1 PYTHONPATH="${OPENPI_OVERLAY:-}" \
  "$OPENPI_PYTHON" -m experiments.phase2.reopen_probe --checkpoint "$PI_CHECKPOINT" \
  --frame-dir "$FROZEN/miss" --predictions "$POLICY_OUT/miss" --out "$OUT/reopen"
"$ROBOTWIN_PYTHON" -m experiments.phase2.audit_loop \
  --run "$LONG_B_NEW" --objects "$OBJECTS" --chunks 38
CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1 JAX_PLATFORMS=cpu \
  OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1 PYTHONPATH="${OPENPI_OVERLAY:-}" \
  "$OPENPI_PYTHON" -m experiments.phase2.reopen_probe --checkpoint "$PI_CHECKPOINT" \
  --frame-dir "$LONG_B_NEW" --positive --out "$OUT/matched"
```

省略 `--sim-write` 只核验原记录、两份决定与预测。分叉回放在开始新分支和动作行之间检查 motion/STOP，两个分支共用 1,200 秒预算。服务与仿真均已退出。两端各通过 166 项测试。私有证据清单共 208 份文件，SHA-256 复验通过，清单摘要为 `70747a6bee8a5bd5263296ddc0bf33b73300711df4803e3086bead992d3fcd4f`。

补充的开爪对照另存 22 份文件，两次采集的 7 个重复条件均复现。第二份清单摘要为 `8cc8e142d30fa2b0ea76f359619d542b6a6bd45e28f81fa1498681b428cd86a8`。
