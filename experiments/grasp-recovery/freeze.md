# 完整任务的冻结记录

2027-01-02，首次运行四个预登记初态之前冻结。三个规定历史上有 75 次可建议接管的机会，冻结监测器全部选择等待或继续观察。附加开发分支的第 672 行达到自然接管条件。技能沿本局实测路径执行 29 行，覆盖 3,447 个物理步；第 701 行实测重新全开，同一蓝块可见，TCP 距开手锚点 1.61 mm。随后从新画面以原文推理并执行 32 行到第 733 行。原文旧回包实际派发 0 行。整套交接只在一个已知开发故障上通过。[回放覆盖](history.md) · [交接验证](restaging.md) · [逐物理步审计](contact-audit.md)

- 使用[预登记清单](pairs.csv)的任务、指令、顺序、种子与原生步数。π0.5 固定 CPU 推理，OMP/MKL 各 4 线程，OpenBLAS 1 线程。SAM 3 仅用于双罐的三路 RGB。两臂各自新启进程，首个推理种子 42，此后每请求加一。
- 同一局最多一次起手调整。短程动作 12 行；远处空手须在本局已测量的双臂姿态中找到满足局部间距、关节和高度限制的返回路径，含开手与收敛最多 32 行，全部扣入本局预算。没有合格路径就记录拒绝原因，原策略继续。
- 视觉未知时原地补拍一次，技能交还时还须确认原目标可见；不足则停止交还。回执未知永久停发。整局窗口自首个观测起 1,200 秒，单次模型返回上限 300 秒。首次取图前卡住的初始化单列基础设施中断，上限 600 秒。任何一次已开始的尝试都保留。
- 实验机使用 SAPIEN 3.0.0b1、mplib 0.2.1、OpenPI 0.1.0、策略端 PyTorch 2.7.1 和 transformers 4.53.2。XR 子模块固定于 `4156958d06ce5a6acf6c74662d5933430df7d534`。只读接触审计用于开发验证，正式任务的决策端只接收共同观测。

私有冻结清单覆盖 27 个文件，包括采集/执行/评分代码、两任务与原生场景配置、权重、统计及两个分词资源。清单 SHA-256 为 `0ee7980b9a8273d325f7d006614d16f415c5189e182882f41bc0d45591e21a52`。启动前逐项检查清单，两组进入同一执行入口。[队列脚本](run_pairs.sh) · [配对审计](../grasp_recovery/score.py)

复现时在冻结代码根目录指定 `ROBOTWIN_ROOT`、`ROBOTWIN_PYTHON`、`OPENPI_PYTHON`、`OPENPI_DATA_HOME`、`OPENPI_OVERLAY`、`PI_CHECKPOINT`、`SAM3_PYTHON` 和 `SAM3_CHECKPOINT`。下列命令中的 COHORT 为本轮私有输出目录，FREEZE 为按现场路径保存的冻结文件哈希清单。队列逐局等候同一卡连续空闲 60 秒，然后按表运行并独立计分。每个 `pair/arm` 路径仅可首发一次。

```bash
COHORT="$OUT/full" FREEZE="$OUT/freeze.sha256" bash experiments/grasp-recovery/run_pairs.sh
"$ROBOTWIN_PYTHON" -m experiments.grasp_recovery.score "$OUT/full" --clips
```
