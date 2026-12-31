# 第 640 行后，原指令能否完成蓝块放置？

2026-12-31 · [暂停检查点](recovery.md#暂停检查点) · [Phase 2 计划](README.md)

## 问题和实验条件

此前三支都在第 640 行停止。任务原文分支已把蓝块抬到桌面上方，另外两支还未充分开爪。这一边界截断了尚在进行的动作。接续时三支使用相同的原生步限，观察任务原文能否完成放置、明确要求恢复的指令能否在更长时间内补救，以及单独要求开爪是否最终会张开。单独开爪的主要观察量是开度。

这是一次开发诊断。三个分支共享第 448 行之前的状态，自此分别使用任务原文、蓝块恢复和单独开爪指令。第 640 行各自的观测已经不同。没有新增上层决定，不改动旧局得分，不计入正式配对。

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

这些数值来自预测的完整 32 行。原生裁判可能在块内提前停止。实际派发行数与实测开度另行核验。本机和实验机各通过 176 项测试，包括首块预测不一致时拒绝派发、提前达标时中止动作块、在原生上限仅执行最后 16 行和物理步证据核对。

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
