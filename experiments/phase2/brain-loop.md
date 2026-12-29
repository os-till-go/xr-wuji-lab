# XR Brain 与 π0.5 的仿真回路

2026-12-29，G-P 接入开发局。原 B02 保持 HOLD，正式配对表不变。沿用[原生接入实验](robotwin-pi05.md)的权重、环境、物体复位参照和裁判。

## 谁能下发动作

独立 XR Harness core 仅监听回环地址。关闭 fastFly，不注册 RAP，平台机器列表必须为空。每个初态创建一个新的 xr-brain 会话并核对 read-only 权限。保留原模型路由 aws/gpt-6.2-astra。每轮只接收一个带当前帧号的 JSON 决定，execute 必须附指令，stop 必须使用空指令。拒绝其他字段、过期帧、工具调用、换模型、非正常结束与缺少图像的回复。每次提交只有一笔，失败不自动重放。

上层能看到原题、三路 PNG、双臂实测、已执行行数与物理步、原生成功标记和上次指令回执。物体真值仅留给事后核对。会话附件的名称、摘要与对象文件都必须匹配才执行。下层独占动作生成，沿用原生 get_obs、Aloha 编解码和 take_action。反馈到达后再生成下一块，不预取旧指令的后续动作。仿真在等待模型时不推进。最后一帧要求 Brain 返回 stop 确认，这个确认不能解释为自主判断任务完成。

## 现场配置问题

私有副本首次 B01 回放的请求已受理，但生成配置为不支持 reasoningEfforts 的路由额外设置 reasoningEffort 为 off。Brain 在推理前报 UNSUPPORTED_REASONING_EFFORT。对照上轮实际 profile，在独立副本的 agent-default-model 下移除此字段并重启该副本，换新会话回放通过。首次失败留档，未派发动作。未改动共享模型、平台或原有配置。

## 范围

这是使用真实 XR Brain 会话 API 的外部仿真调度。平台没有设备控制权，π0.5 进程经私有管道把动作块交给唯一的 RoboTwin 进程。这里验证跨轮传令、观测反馈、原生执行和终态确认。平台的 VLA 模板协商、Watcher 联动、RAP 控制权交接与行内中断仍需另外验证。

## 首轮失败与四块开发验证

首个 B01 会话 dev1-B01 实际执行 32 行、3,989 步。第二轮已经收到反馈和模型回答，首版校验器要求每轮出现 request/context，实际第二轮没有此事件，因而拦截下一次派发。该进程退出，未生成完整停止回执。改为逐轮核对 assistant/message 中的模型来源，同时检查所有出现的 request/context。用原始事件和附件复验两轮通过，重新复位开新会话，未补发旧指令。

两个 dev2 探针都以四块为限。每局有 4 次 execute 和 1 次终帧 stop 确认，15 张 PNG 逐张配对。逐行比对策略原始解码值与实际下发值，逐物理步核对裁判序列。以下两局均未达标，到诊断上限就停止，不能当成完整任务失败。

| 记录 | 动作行 | 累计物理步 | 反馈与物体位姿 |
|---|---:|---:|---|
| dev2-B01 | 128 | 9,194 | Brain 先要求左臂抓红块，随后要求抬升检查，再要求放下。第 3 块结束时红块高于初态 94.66 mm，第 4 块末回到桌面，平面位置已移动。绿块、蓝块尚未移动。第 55 行左臂 TOPP 规划未通过，保留原生回退与实测轨迹 |
| dev2-C01 | 128 | 10,884 | Brain 发现左罐倒下，要求重新抓取，右臂携罐移向盒子。右罐第 3 块末高于初态 151.21 mm，第 4 块末仍高 108.62 mm，右夹爪未完全张开 |

两项分别有 63、70 行的原始夹爪预测至少一侧越过 [0, 1]，沿用原生限幅。没有人为续接或更改任务。诊断窗口截断了已在进行的抓放，后续改用新局和原生步限，保留同一模型、提示与每块 32 行的策略。

## C01 完整开发局

**long1-C01 原生成功。** seed 100000，demo_randomized。8 次动作请求，最后一块只用 2 行。累计 226 行、16,599 步、66.396 s 仿真时间。首帧到成功末帧约 171.2 s，含首次加载策略。取得终帧确认和策略退出约 181.7 s。9 次 Brain 回答，27 张图核对一致。规划无拒绝，69 行存在夹爪越界。仅第 16,599 步返回成功，之后未再执行。

第三块末左罐和右罐分别比初态高约 116、193 mm。左罐先放下，随后右臂向盒中转移。最终指令要求放开右夹爪并撤离，裁判通过时即停止，未继续执行撤离。原生裁判检查两罐到盒内功能点的平面距离和夹爪命令开度。成功时左右夹爪命令约为 0.971、0.802，实测开度约为 0.973、0.676。本局未验证松开后长期稳定、两罐直立或双手完全撤离。

## RUA-R1 与 Ora 的接入条件

RUA-R1 最终版的 BF16 权重至少占 50.96 GiB，尚未计算运行时与上下文。共享的四张 4090 均有其他计算任务。没有占用多卡、替换量化版本或混用 Stage1。R 组尚需独立可用的推理服务及同协议验证。

[Ora 官方控制器](https://github.com/amazon-far/Ora/blob/3b4afb595d9d7cfd4b77d87a8066e5eedafa77e6/ora/robot/controllers.py)用每块开始时的实测末端位姿作固定参照。每臂为 xyz、旋转矩阵前两列和夹爪。相对旋转左乘参照旋转，平移增量直接加上参照位置，进入 IK 前减去对应机械臂的坐标原点。YAM 的夹爪 0 表示张开，与本次实测开度方向相反。

[离线检查](ora_frames.py)故意假设两套世界坐标和 TCP 完全一致，暂用 1 减实测开度表示闭合度，仅用于发现不匹配。使用官方 FP8 归一化摘要，检查 dev2 两局各 5 个边界帧。两项初态均有 7/20 维在 q01 到 q99 之外，全部 10 帧的双臂 x 坐标均超出各自区间。相对旋转重新编码与还原的最大矩阵元素误差为 2.23 × 10⁻¹⁶ 以内。分位数越界是排查线索，不能作为机械限位。还需要世界与抓取坐标系标定、夹爪行程、时序及 IK 核验。本次未加载 Ora 或向仿真发送这些假设坐标。

## 复现与审计

准备[独立 core](../../vendor/xr-harness/DEPLOY.md#site-configuration)，使用新的 dataRoot、profile 和回环端口，rap.address 置空、rap.select 与 harness.fastFly 为 false。模型必须支持图片。不要把密钥、站点配置、会话或原始图像放进版本库。SITE 指向本次 core 的站点文件，OBJECTS 指向该 dataRoot 下的 harness/attachments/v1/objects。下面的 REF 指向[预检通过](preflight.md)的 reference.json，RESET 为[同初态的原生观测](robotwin-pi05.md)，CHECKPOINT 与解释器设置沿用该文档。仿真卡、主机内存和运行目录需先核对，不能复用旧任务。

```bash
set -eu
umask 077
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1
export PYTHONDONTWRITEBYTECODE=1
mkdir -p runs
RUN=$(mktemp -d "$PWD/runs/brain-XXXXXXXX")/episode
CHUNKS=25
"$ROBOTWIN_PYTHON" -m experiments.phase2.robotwin_probe \
    --reference "$REF" --out "$RUN" --reset "$RESET" --checkpoint "$CHECKPOINT" \
    --device cpu --sim-write --brain-site "$SITE" --chunks "$CHUNKS"
"$ROBOTWIN_PYTHON" -m experiments.phase2.audit_loop \
    --run "$RUN" --chunks "$CHUNKS" --objects "$OBJECTS"
```

短测两项均用 4。完整 C01 为 25，B01 为 38，分别覆盖 800、1,200 行。每局在原生成功、原生步限、模型主动停止、外部 STOP 或 1,200 s 预算中先到者停止。最后一块不补齐，停止后不再派发。遇到不完整回执或异常退出，只保留记录并单独核验。审计器针对收到终帧确认或模型主动 stop 的完整记录，不将错误退出或外部中断自动判为已确认。复验时用采集端 Pillow 环境，以便逐字节重建 PNG。仅做 Ora 坐标检查时另运行以下命令。

```bash
python -m experiments.phase2.ora_frames --run "$RUN" --stats "$ORA_FP8_NORM_STATS"
```
