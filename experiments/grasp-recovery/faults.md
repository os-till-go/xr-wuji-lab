# 四对条件性故障接续的核验和入口

2027-01-02，仅检查发布物和现场代码，启动故障场景 0 次，派发动作 0 行。待完整任务四对全部审计、没有 A 成功而 B 失败或执行权冲突、仍缺恢复证据时，才评估是否进入接续。四条发布记录的人工故障标签都是 Wrong Pose。标签不能说明夹爪为空。[预登记协议](protocol.md) · [固定上游索引](https://github.com/RUCKBReasoning/RoboRecover/blob/1b5f9a37417e737a35431e7d4f093fecec308a57/index.csv)

| RoboTwin 索引 | 任务 | seed / episode | 标签阶段 | 已执行行 | 原生总上限 | 剩余行 |
|---|---|---:|---|---:|---:|---:|
| 26 | 三色排序 | 20 / 20 | Approach | 429 | 1,200 | 771 |
| 27 | 三色排序 | 1 / 1 | Approach | 421 | 1,200 | 779 |
| 42 | 双罐入盒 | 33 / 33 | Approach | 36 | 800 | 764 |
| 166 | 双罐入盒 | 18 / 18 | Place | 176 | 800 | 624 |

每条均为 `demo_clean`，动作为两个机械臂各 7 维的原生 `qpos`。核对固定发行版的主索引、测试集顺序、逐条 JSON、NPZ 和元数据摘要；四条均满足“已执行动作数 = 注解行号 + 1 = 快照计数”，原场景未终止。未来 A/B 应使用各自故障条目内同一段原始英文指令。例如索引 166 的指令提到两个相同可乐罐，外观不足以消除手和罐的歧义时只能保留未知。逐条原文可通过只读程序打印。[核验入口](../grasp_recovery/faults.py)

## 现场可复现性

RoboRecover 锁定 RoboTwin `c3ddfa8b97d5519efa828b075999bd0006778e5e`，依赖锁对用于生成原始轨迹的历史版本标记为 `historical_revision_verified: false`。实验机 SAPIEN `3.0.0b1`、MPLib `0.2.1` 和规定版本一致。现场用于 π0.5 的 `rt_eval/RoboTwin` 是补丁目录，未保留 Git 元数据。两项任务源码及原生步限文件与上游锁定版本逐字节一致；现场 `demo_clean.yml` 多一行 `eval_instruction: seen`。现场基础任务、机器人和规划器三份源码与发布的 overlay 均有差异。这些静态对照不能证明录制时的接触状态、控制器记忆或求解轨迹可以在现场逐步复现。[环境锁](https://github.com/RUCKBReasoning/RoboRecover/blob/1b5f9a37417e737a35431e7d4f093fecec308a57/dependencies.lock.json) · [上游 RoboTwin 安装说明](https://github.com/RUCKBReasoning/RoboRecover/blob/1b5f9a37417e737a35431e7d4f093fecec308a57/docs/ROBOTWIN.md)

上游默认协议清空策略历史并提供全新的动作预算。上游 loader 在 replay 返回前将 `take_action_cnt` 归零，snapshot 恢复入口也会归零。这里的接续要保留已花掉的 429、421、36 或 176 行，技能和策略继续共用表中剩余行数。执行成功的前缀、配对总时长、故障后的用时及启动成本应分开记，最终成绩仅计入条件性接续表。[上游计分协议](https://github.com/RUCKBReasoning/RoboRecover/blob/1b5f9a37417e737a35431e7d4f093fecec308a57/metadata/PROTOCOL.md) · [上游 loader 源码](https://github.com/RUCKBReasoning/RoboRecover/blob/1b5f9a37417e737a35431e7d4f093fecec308a57/roborecover/loader.py)

## 如何建立故障边界

1. 目前四份发布包有原生动作、初始手部状态、场景初末状态及物理/控制器快照，均缺少前缀的逐块三路 RGB 和逐行完成回执。直接载入末端快照不能重建“空手持续了几块”或先前哪个开爪位姿对应目标。缺失证据记为未知，禁止用 `error_type`、对象位姿或原生裁判作监测器输入。
2. 条件满足后采用统一的前缀回放方式。独立复位为发布条目的 episode、seed、配置和原指令，比较公开初态。由当前仿真唯一执行端从零执行已记录的原生动作，保存每行命令、规划和物理步返回，在第 0 行、每 32 行及实际故障边界取三路 RGB 和实测双手状态。两组监测器在这段历史上只观察。前缀的收尾可能少于 32 行，不能为凑整补动作。
3. 前缀原生失败、中途达标、行数错误或记录有断点，均不进入故障后推理。到临界行时先离线比对与 NPZ 同序的物体姿态和速度、关节位置和速度、根姿态、关节驱动目标和双爪命令，绝对容差沿用上游的 `1e-5`。检查控制器计数仍在已执行行、原生预算仍为表中总上限。A/B 两次回放还须相互比较边界图像、原生状态和物理步。只读入口提供 `compare_state` 和 `check_checkpoint`，可直接审计采回的数值；当前尚无四条在场复现的证据。[上游物理回放与快照](https://github.com/RUCKBReasoning/RoboRecover/blob/1b5f9a37417e737a35431e7d4f093fecec308a57/overlays/RoboTwin/script/robotwin_handoff.py)
4. 条件性入口从第 0 行起独占执行，按顺序登记每个真实回执、三路观测指纹和逐行双手实测。公开动作走 `recorded_prefix`，不消耗策略请求或技能配额。只有到达同一非终态边界并通过快照、行数和本局全程观测核验，才能发出 `verified_fault_prefix`。此后 A/B 仍使用完整局的原指令策略、同一监测器和已验技能，故障后的第一个策略请求使用种子 42。接近史不足只能报未知，执行中断停留在原记录。墙钟从首次观测开始，包括本次回放及模型加载。发布物没有原录制的墙钟耗时。[条件性运行入口](../grasp_recovery/fault_run.py) · [独占执行器](../grasp_recovery/restaging.py)

## 复现静态核验

`RELEASE` 指向固定的 RoboRecover 发布目录，`ROBOTWIN` 指向待核对的本机环境。以下命令不创建仿真。本机与实验机使用真实发布物所得的 JSON 逐字节一致，SHA-256 为 `75e3c76da94a46eddbe7309b228d2fbfa0ab447cb9aafc96b5dacd136b3c292c`。服务器本轮私有证据目录名为 `grasp-fault-intake-kaHwBXkU`，含发布文件和 `intake.sha256`。物理复现和计分均待运行条件满足。

```bash
python -m experiments.grasp_recovery.faults --release "$RELEASE" --robotwin "$ROBOTWIN"
python -m unittest discover -s tests -p test_grasp_faults.py
```

## 条件满足后的配对运行

运行入口会从原始八局重新审计完整局结果。目前将“仍缺恢复证据”按完整局没有仅 B 成功的有效配对判定。四对须均已匹配、无误伤且费用记录完整。接续顺序预定为 26 A/B、27 B/A、42 B/A、166 A/B，各局保持主任务原指令和独立复位。输出固定在完整局目录的 `fault-continuations/RR编号/组别`。每次首先独占创建尝试目录，同一组不能重跑覆盖，已有回执未知、交还未确认或观测到误伤会暂停扩量。

每个组在共享机确认空卡后分别调用下列入口。环境变量沿用完整局的 RoboTwin、OpenPI 与 SAM 3 设置。脚本中的 `INDEX`、`ARM` 对应本次配对及组别。技能交还没有完成或物理复现偏离时，保留该记录和成本。

```bash
CUDA_VISIBLE_DEVICES="$FREE_GPU" nice -n 15 "$ROBOTWIN_PYTHON" \
  -m experiments.grasp_recovery.fault_run --full "$COHORT" --release "$RELEASE" \
  --index "$INDEX" --arm "$ARM" --checkpoint "$PI_CHECKPOINT"
"$ROBOTWIN_PYTHON" -m experiments.grasp_recovery.fault_score \
  --full "$COHORT" --release "$RELEASE" --clips
```

本机与仿真服务器各通过 6 项条件性适配测试。独立合成样例执行了 32 + 4 行前缀，故障边界的 B 组用本局已见开爪锚点接手，再交还给原指令策略。两组故障后的首次预测均使用种子 42，首次干预前轨迹匹配。另一合成样例改变故障点关节速度，执行器在前缀末拒绝交还，两组均不可能据此得到成功。服务器 CPU 核验清单 SHA-256 为 `8d76f14e117e6c115ebd717e69827a4626a085879192ab939810d07f7b92f08f`。真实故障场景的初态与故障边界仍须在运行时验证。[定向测试](../../tests/test_grasp_faults.py) · [接续独立计分](../grasp_recovery/fault_score.py)

## 两个任务的开发环境复现

1 月 2 日在 GPU 0 用独立开发种子 73123、episode 3、`demo_clean` 核对了两项任务的初始化和原生 `qpos` 回放。每个任务独立复位三次。每次由相同初始命令生成两行固定的小幅双臂关节移动，双爪保持打开。三条路径分别是锁定版的官方 `build_task_args` 加 `replay_steps`、同一锁定版加本实验的 Worker 和逐行捕获、现场原有 `rt_eval/RoboTwin` 加同一适配器。共 6 次复位、12 行动作、990 个物理步。这项检查未调用策略或训练模型。[官方回放实现](https://github.com/RUCKBReasoning/RoboRecover/blob/1b5f9a37417e737a35431e7d4f093fecec308a57/overlays/RoboTwin/script/robotwin_handoff.py)

| 单次结果 | 排序，三条路径 | 双罐，三条路径 |
|---|---|---|
| 动作行数、物理步数、仿真频率 | 2 行、165 步、250 Hz | 2 行、165 步、250 Hz |
| TOPP 第 1 行采样数（左、右） | 79、67，均成功 | 79、67，均成功 |
| TOPP 第 2 行采样数（左、右） | 86、70，均成功 | 86、70，均成功 |
| 首末三路 RGB、原生状态、实测双臂和物体位姿 | 同任务三条路径完全相同 | 同任务三条路径完全相同 |
| 首末 PhysX packed 字节、物体速度、关节位置速度、根姿态、关节驱动和双爪命令 | 同任务三条路径完全相同 | 同任务三条路径完全相同 |
| 已执行两行命令、规划回执、逐物理步裁判和时钟 | 同任务三条路径完全相同 | 同任务三条路径完全相同 |

官方 `qpos` 路径逐行调用原生 `take_action`。原生内部每个物理步会更新渲染和判定；发布的 `replay_steps` 不额外在每行读取三路 RGB。实验适配器还要在动作行之间调用 `get_obs`、核对时钟并留存画面。上述对照在这两行测得同样的物理状态和结果。现场与发布版源码存在差异，长前缀或者持续接触是否还能完全复现，要在相应故障边界重新比对。

已为条件性首发准备私有目录 `grasp-fault-runtime-OkDLaTKZ`。其中的 RoboTwin 是锁定提交的独立 checkout，24 个发布 overlay 文件经官方清单复核。唯一的采集改动在原生 `take_action` 的 TOPP 分支完成之后，把已有的左右臂成功标志和样本数写进 `last_plan` 供执行端读取。删除这一行即可逐字节还原发布文件，其余 23 个 overlay 文件均与发布摘要一致。运行时保留 MPLib 的双臂 TOPP，将 `ROBOTWIN_SKIP_CUROBO_PLANNER` 置为 1。两个任务用到的机器人、罐和盒模型及所需目录元数据共 658 个文件，均从已部署资产复制并按源文件摘要复核。第一次加载发现缺少原版在导入时读取的物体目录索引，实际执行了 0 行；已保留日志、补齐索引并重新独立复位。

私有目录还保留 6 份动作记录、首末原图及物理快照、核验程序和汇总。读入其中的 `fault-env.sh` 可设置上文条件性命令所需的 `ROBOTWIN_ROOT`、`RELEASE`、`FAULT_LAB` 及规划环境，切换到 `"$FAULT_LAB"` 后运行。该目录的适配器对应提交 `f664889`。正式八局的环境和计时单独冻结。开发 smoke 期间 GPU 1 继续用于正式队列。

| 清单 / 输出 | SHA-256 |
|---|---|
| 运行时与适配器 45 条清单 `runtime.sha256` | `b671a3d122e41b79616ab44e4db98c3a1a9f9a2b4e24f5bcfd255754321aba53` |
| 61 条开发检查证据 `smoke.sha256` | `44a01ab5fc91391544b96932334e6658f1133207e0b49ae50d96b6c40b8e29d4` |
| 资产清单 `assets.sha256` | `f978d988f5245d6f07d5d49ec638543ed3b85fe05bc08311ce2e76a59260539c` |
| 六次开发检查的数值对照 `comparison.json` | `84a427b0d6331d720c24bae7bac5169d7c767fefa1e6bf769fc685c32fd47b66` |

```bash
cd "$FAULT_RUNTIME"
sha256sum -c --quiet runtime.sha256 smoke.sha256
(cd RoboTwin && sha256sum -c --quiet ../assets.sha256)
source ./fault-env.sh
cd "$FAULT_LAB"
```
