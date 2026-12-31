# 第 640 行后，原指令能否完成蓝块放置？

2026-12-31 · [暂停检查点](recovery.md#暂停检查点) · [Phase 2 计划](README.md)

## 三支均已到达原生步限

**任务原文使 π0.5 重新开爪、抓蓝块、放到绿块右侧，但排列精度未过关。** 单独要求开爪时，策略在较晚阶段自行抓起并搬动了蓝块，没有持续保持张开。明确要求重抓蓝块的分支没有充分开爪。三支都未在 1,200 行内达标。

| 固定指令 | 首次实测 ≥ 0.5 / ≥ 0.8 的行号 | 最大实测开度 | 末帧从左至右 | 累计物理步 | 首帧到末帧 |
|---|---:|---:|---|---:|---:|
| 任务原文 | 501 / 505 | 1.000 | 红、绿、蓝 | 74,424 | 225.2 s |
| 蓝块恢复 | 均未达到 | 0.226 | 蓝、红、绿 | 75,289 | 227.2 s |
| 单独开爪 | 769 / 823 | 0.999 | 红、蓝、绿 | 71,754 | 222.7 s |

![三支从第 448 行到第 1200 行的左爪实测开度和蓝块高度变化](recovery-comparison.png)

[下载 75 个观测边界的去敏数据](recovery-boundaries.csv)。每支接续前先核对 640 行，接续后各执行 560 行，18 个动作块，最后一块实际执行 16 行。各支从抓空到步限的 752 个行末读数用于计算表中的开度。图中每个点是一次重观测，不能用来推断块内峰值。

蓝块恢复分支在新增的 34,912 个物理步中始终测到非零桌面接触冲量。实测开度在第 962 行达到峰值。单独开爪分支在第 960 行末蓝块比抓空时高 94.27 mm，随后又放到绿块左边。到第 1,200 行左爪虽已重新张开，蓝块仍与指端、另一物体和桌面有接触记录。单独要求开爪无法保证夹爪保持张开，也不能充当停止动作。

三支的新增动作共 1,680 行，逐步核对 99,179 次原生判定。没有发生 TOPP 规划回退。任务原文、蓝块恢复、单独开爪分别有 150、62、100 行至少一侧原始夹爪预测越过 [0, 1]，均交给原生限幅。三支合计 54 份新预测在 CPU 上全部复现，导出的 CSV 与只读复算逐字节一致。旧检查点未改动。新清单 370 份文件均复验通过，清单 SHA-256 为 `b3d1b2746b86f9c4ad7856bac00c264eb016ce4b44ac5e585461cf24acc7a5fb`。

## 问题和实验条件

此前三支都在第 640 行停止。任务原文分支已把蓝块抬到桌面上方，另外两支还未充分开爪。这一边界截断了尚在进行的动作。接续时三支使用相同的原生步限，观察任务原文能否完成放置、明确要求恢复的指令能否在更长时间内补救，以及单独要求开爪是否最终会张开。单独开爪的主要观察量是开度。

这是一次开发诊断。三个分支共享第 448 行之前的状态，自此分别使用任务原文、蓝块恢复和单独开爪指令。第 640 行各自的观测已经不同。没有新增上层决定，不改动旧局得分，不计入正式配对。

### 任务原文分支的放置过程

**蓝块已落桌并保持稳定，排序未通过。** 第 640 行末绿蓝两块的前后差为 32.452 mm。第 672 行两爪命令均超过 0.8，红绿蓝已经按 x 从小到大排列，红绿、绿蓝的 x 差为 101.151、72.714 mm，红绿的 y 差为 21.209 mm。此时唯一不满足的条件是绿蓝的 y 差为 30.812 mm，超过严格上限约 0.812 mm。

| 动作行 | 物理步 | 证据 |
|---:|---:|---|
| 645 | 42,066 | 接触列表首次含桌面，冲量为零，蓝块中心仍高 774.261 mm |
| 657 | 42,459 | 首次测到非零桌面接触冲量，蓝块仍接触两指 |
| 661 | 42,549 | 两爪命令首次均超过 0.8，两指仍接触蓝块 |
| 664 | 42,614 | 两爪命令均超过 0.8、桌面冲量为正且蓝块仅接触桌面，首次同时满足 |
| 744 | 45,900 | 最后一次出现桌面之外的接触，随后 28,524 个物理步只接触桌面 |
| 1,200 | 74,424 | 原生步限，左爪实测闭合，绿蓝 y 差 33.417 mm，未达标 |

从第 673 行到终点，蓝块各物理步中心相对终点的最大偏差小于 0.001 mm。第 928 行至第 960 行之间，绿块中心 y 从 −194.909 mm 附近移到 −197.515 mm，绿蓝差继续增大。没有修改裁判容差。一次稳定放下和整局成功分别记录。

### 针对放置误差的单次对照设计

第 640 行蓝块仍在手中。可能是此时保持高层任务原文导致释放位置不准，也可能剩余的一个动作块对指令变化不敏感。只用此前[第 460 行达标的 B01](brain-loop.md#b01-同初态新局成功)中第 14 帧已有的放置指令，与任务原文在同一第 640 行观测和噪声种子 62 下比较。不添加坐标、方向提示、容差或人工位移，不搜索新措辞或种子。先复现原文预测，若动作变化再独立回放一次。上限一个动作块，到首次原生达标或第 672 行停止。比较是否释放、绿蓝 y 差和裁判。若两边均不能达标，不能宣称该改令可以恢复。即使达标也仅说明该状态对替代指令敏感，不能据此估算上层在线收益。

CPU 预检复现了原文组第 20 帧的预测。换用已有放置指令后，模型处理过的三路图像相同，指令编码不同。32 行预测中，关节命令的最大绝对变化为 0.016621 rad，夹爪命令的最大绝对变化为 0.024165。两组原始左爪命令均在第 661 行首次超过 0.8。实际受力与松爪时刻需用物理步记录核实。

## 怎么接续

1. 复核检查点清单、原始 B01 额度中断与三份已停止的恢复分支。保留原有的 STOP。每支新建独立仿真，从同一 B01 初态复位，按原记录回放前 448 行及相应分支的 192 行。逐行比对命令、规划、物理步、原生判定和分支的左爪实测值。复核 21 个边界的三路相机、关节、夹爪和物体位姿。
2. 使用每支第 640 行的原生观测独立做一次 CPU 推理，噪声种子 62。仿真在第 20 帧重新预测，要求图像、编码和动作摘要与对应的离线预测相同才执行。之后每 32 行重观测，噪声种子等于 42 加帧号，持续使用该分支原有指令。
3. 首次原生达标或到第 1,200 行就停止，最多增加 560 行。每支从独立回放开始共用 1,200 秒保护时限，每行动作前检查本支 STOP。未完整收尾的记录单列，不能当成任务失败。首帧到终帧耗时包含本次回放和加载策略，用时不能代表从头在线决策的耗时。
4. B01 原生裁判要求红绿蓝的 x 坐标递增，相邻 x 差小于 130 mm、y 差小于 30 mm，左右爪命令均大于 0.8。它没有检查物体高度或实测开度。新增动作执行期间每个物理步记录蓝块坐标、接触对象、桌面接触冲量和原生命令。按蓝块的实体身份识别接触，避免三块同名造成误判。裁判达标后不再推进物理步。

## 仿真前的检查

检查点和三支共 177 份仿真证据通过 SHA-256 复核。此前蓝块恢复分支的六份 CPU 预测已复算。本次按各自记录的观测和噪声复算其余两支的 12 份预测，图像、token 与动作摘要全部一致。

| 第 640 行对应的分支 | 下一块内的最大左爪命令，限幅后 |
|---|---:|
| 任务原文 | 1.00000 |
| 蓝块恢复 | 0.00965 |
| 单独开爪 | 0.00324 |

这些数值来自预测的完整 32 行。原生裁判可能在块内提前停止。实际派发行数与实测开度另行核验。本机和实验机各通过 179 项测试，包括首块预测不一致时拒绝派发、提前达标时中止动作块、在原生上限仅执行最后 16 行、区分零冲量接触和实际受力，以及限定放置对照统计范围。

## 复现

沿用[原始记录和解释器](recovery.md#复现)。PREVIOUS 为有三支完整证据的检查点目录。每次选择一个 MODE，依次为 task、recover、open。每支单独确认空卡。模型权重、原始图像、请求和日志只留在实验机。

```bash
set -eu
umask 077
mkdir -p runs
OUT=$(mktemp -d "$PWD/runs/finish-XXXXXXXX")
(cd "$PREVIOUS" && sha256sum --check --quiet checkpoint.sha256 controls.sha256 success.sha256 motion.sha256)
export HF_HUB_OFFLINE=1 JAX_PLATFORMS=cpu OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=4 MKL_NUM_THREADS=4
MODE=task
args=(-m experiments.phase2.finish_recovery --source "$LONG_B" --objects "$OBJECTS"
      --previous "$PREVIOUS" --mode "$MODE" --control "$OUT/control-$MODE.json")
CUDA_VISIBLE_DEVICES="" PYTHONPATH="${OPENPI_OVERLAY:-}" nice -n 14 \
  "$OPENPI_PYTHON" "${args[@]}" --checkpoint "$PI_CHECKPOINT" --predict-only

check_idle_card() {
  local pids free
  pids=$(nvidia-smi -i "$FREE_GPU" --query-compute-apps=pid --format=csv,noheader)
  free=$(nvidia-smi -i "$FREE_GPU" --query-gpu=memory.free --format=csv,noheader,nounits)
  test -z "$pids" && test "$free" -gt 22000
}
check_idle_card
sleep 10
check_idle_card
CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES="$FREE_GPU" nice -n 14 \
  "$ROBOTWIN_PYTHON" "${args[@]}" --out "$OUT/$MODE" --checkpoint "$PI_CHECKPOINT" --sim-write
CUDA_VISIBLE_DEVICES="" "$ROBOTWIN_PYTHON" "${args[@]}" --out "$OUT/$MODE"
```

最后一条命令只读复算。新目录中的 `prefix.jsonl`、`replayed.jsonl`、`actions.jsonl` 分别记录 1 至 448、449 至 640 和第 641 行开始的动作。`placement.jsonl` 仅含新动作对应的物理步，`finish.json` 保存审计汇总。

三份 `finish.json` 齐全后比较。校验第 448 行共同状态、每支第 640 行前缀以及停止记录，逐帧用 CPU 重算新请求。任一预测不一致时不导出数据。可省略 `--checkpoint`，改用仿真解释器仅核对已有记录。

```bash
CUDA_VISIBLE_DEVICES="" PYTHONPATH="${OPENPI_OVERLAY:-}" nice -n 14 \
  "$OPENPI_PYTHON" -m experiments.phase2.compare_recovery \
  --source "$LONG_B" --objects "$OBJECTS" --previous "$PREVIOUS" \
  --root "$OUT" --checkpoint "$PI_CHECKPOINT" --out "$OUT/boundaries.csv"
```

CSV 中每行对应一个观测边界。蓝块高度变化和平面位移均相对第 448 行。终端输出的首次开爪和最大开度使用第 449 行起的每行动作末读数，包含第 640 行之前的部分。

### 单块放置对照的复现

先按上述命令复核任务原文分支。LONG_B_NEW 指向此前第 460 行达标的 B01。对照程序先审计该局及附件，再读取第 14 帧已记录的指令。同一份控制输入使用独立文件，避免与原文组混淆。

```bash
args=(-m experiments.phase2.finish_recovery --source "$LONG_B" --objects "$OBJECTS"
      --previous "$PREVIOUS" --mode task --placement-source "$LONG_B_NEW"
      --control "$OUT/control-place.json")
CUDA_VISIBLE_DEVICES="" PYTHONPATH="${OPENPI_OVERLAY:-}" nice -n 14 \
  "$OPENPI_PYTHON" "${args[@]}" --checkpoint "$PI_CHECKPOINT" --predict-only
check_idle_card
sleep 10
check_idle_card
CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES="$FREE_GPU" nice -n 14 \
  "$ROBOTWIN_PYTHON" "${args[@]}" --out "$OUT/place" --checkpoint "$PI_CHECKPOINT" --sim-write
CUDA_VISIBLE_DEVICES="" "$ROBOTWIN_PYTHON" "${args[@]}" --out "$OUT/place"
```

以下命令只读核对两组的相同前缀、原始记录、预测及停止原因。比较范围限于第 640 行之后的首个动作块。若任一组提前达标，使用该组首次达标帧，不补齐动作。输出中 `green_blue_abs_dy_change_mm` 为改令组减去原文组的绿蓝 y 绝对差，负数表示间距缩小。原生成功标志直接取自对应边界。

```bash
CUDA_VISIBLE_DEVICES="" "$ROBOTWIN_PYTHON" -m experiments.phase2.compare_placement \
  --source "$LONG_B" --objects "$OBJECTS" --previous "$PREVIOUS" \
  --root "$OUT" --placement-source "$LONG_B_NEW"
```
