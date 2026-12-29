# Phase 2 离线预检 · 2026-12-29

**结论**　两批共 40 个配对条目核对通过。固定版 XR 平台对现有 RoboTwin 2.0 的 OpenPI 模板返回 `compatible=false`，原因是 `joint_policy_contract_missing`。G-P 与 R-P 暂时无法按此路径执行。Ora 仍需单独核实本体和接口。此次未加载模型、未启动模拟器，也没有任何正式样本。

## 复现

在仓库根目录使用已初始化的两个固定子模块、Python 3.12、requirements.txt 和 PyYAML 6。

```bash
python -m experiments.phase2.preflight
python -m unittest discover -s tests -p test_phase2.py -v
```

命令只在内存和临时目录生成设备描述。退出码为 0 表示完成检查，执行接口能否匹配请看 `openpi.compatible` 和 `openpi.reasons`。不传参数时使用每侧六个测试关节名。要复核实际输入，可传入[第一阶段 XR 视觉探针](../../docs/reports/xr-default-observation-20261229.md)的完整 RoboTwin 输出目录。

```bash
python -m experiments.phase2.preflight --run runs/b01-gateway
```

回放只读同一目录内的 reference.json、artifacts/responses 中的归档及 artifacts 中的原始 PNG。先核对每份观测归档的文件摘要，再定位唯一的第 0 步样本，检查十项时钟、任务、种子、步限、指令、双臂读数和三路 RGB 复位摘要。归档里记录的原机绝对路径不参与文件查找。原始数据留在本地。

## 逐项结果

| 项目 | 结果 |
|---|---|
| 配对与顺序 | B01、C01 首批 8 条，其余初态 32 条。对照 cases.py 逐行检查组号、模型、执行器、任务、种子、配置和轮换顺序。输出全部初态的指令摘要供后续核对 |
| XR 声明协商 | 用与第一阶段相同的私有适配器和静态 worker 生成 RAP Describe，调用平台原版 negotiate。三路 RGB 均匹配，关节控制接口未通过 |
| B01 原始复位回放 | 直连组和私有网关组分别为 77.003733 和 79.188059 ms。两份原始状态只有 gripper 开度，原版编码器均在左臂的 gripper_native 处拒绝 |
| C01 原始复位回放 | C01 独立对照的真实复位取图跨度为 81.869569 ms，同一编码器在左臂 gripper_native 处拒绝，与 B01 一致 |
| 合成夹爪对照 | 保留实测关节、原始图像和指令，仅给编码器提供合成左右夹爪值 0.25 和 0.75。输出顺序为左六关节、左夹爪、右六关节、右夹爪，共 14 维。三路均为 3 × 240 × 320，分别对应 cam_high、cam_left_wrist、cam_right_wrist |
| 关节动作时序 | 固定版 worker 的 _plan 在合成关节与夹爪目标上，省略 duration_s 得到 125 个物理步，指定 0.04 s 得到 10 步。此处仅计算插值，无物理推进和到位判定 |

## 接入前需要解决的问题

[XR OpenPI 模板](../../vendor/xr-harness/xr-cerebellum/docs/reference/VLA_BACKENDS.md)面向 RoboDojo ARX-X5，目标为每 40 ms 一行。当前 [RoboTwin 声明](../../vendor/xr-harness/rap-runtime/src/rap/adapters/robotwin/profiles.py)的关节动作间隔为 4 ms。[平台关节接口](../../vendor/xr-harness/xr-cerebellum/cerebellum/robot/src/cerebellum_robot/motion_bridge.py)还检查双臂同步、关节次序、夹爪单位和原生反馈字段。改变 duration_s 只能影响单次规划插值，无法证明持续控制频率、同步和模型标定。

下一步先查目标 checkpoint 的训练本体、归一化统计和夹爪开闭方向，再按原生实现对同一帧比较预处理与动作解码。确认语义后才能实现设备适配，保留真实物理步与模型行周期。禁止把 gripper 直接改名为 gripper_native 充作证据。两组决策器仍须独立通过共同回执、子目标改令和停止验证。未验证的组合保持 planned。

## 实验机资产核对

在实验机已知 RoboTwin、PyRUA、模型缓存和 FR3 训练输出目录内做只读盘点。下表依据配置、目录清单及文件大小，不加载权重或启动推理服务。未定位到的资产仍可能保存在其他目录或由外部服务提供。

| 候选资产 | 已核实的事实 | 接入判断 |
|---|---|---|
| LeRobot π0.5 base | 配置声明三路 224 × 224 RGB、32 维 state 与 action、50 行动作块。缓存含约 14.47 GB 的 safetensors 文件和前后处理配置 | 32 维可能包含 padding，尚无该模型对应本次双臂的索引映射与归一化依据。不能按前 14 维截取 |
| FR3 与 Wuji 的 π0.5 训练产物 | 两个训练输出的第 5000 步配置均为两路 480 × 640 RGB、27 维输入状态和 27 维动作 | 本体与本次 Aloha-AgileX 双臂不同。单独保留，不作为 P 组 |
| PyRUA 和 RPent | 找到 PyRUA-Coder 1.0 源码、RPent 实现以及 PyRUA-Lean-Coder 权重候选 | 未核实 RUA-R1 最终权重或对应推理服务，不用其他模型代名 |
| Ora | 已检查的候选目录中未定位到可验证的适配器和权重 | 需要先取得本体、状态动作和推理协议证据 |

首先确定适用于本次 RoboTwin 双臂任务的策略、训练配置和统计文件。按同一实测输入比对原推理和 XR 适配器，再验证下发与反馈。单一路线先打通时沿用[原计划](README.md)的两组比较。上述盘点和合成编码均不计作 G-P、G-O、R-P、R-O 试验。
