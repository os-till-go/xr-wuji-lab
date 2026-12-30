# B01 抓空后，π0.5 会重新开爪吗？

2026-12-30 · [上轮抓空回放](tool-free.md) · [Phase 2](README.md)

上轮两条上层指令分别执行 32 行，左夹爪仍闭合。可能是一个动作块不足以完成重新定位，也可能是连续更新观测后策略仍不发出开爪命令。本轮固定三个文本条件，比较首块预测和连续六块的实测开度。只做开发诊断，不计入四组正式配对。原始额度中断局仍记为未知。

## 固定帧预测

从已审计的 B01 中断记录取第 448 行末的第 14 帧。左夹爪原生命令 0.00105，实测开度 0。三路相机和原生关节向量保持一致。每个种子都用同一份初始噪声对照三种指令，表中为 32 行内左夹爪命令限幅到 [0, 1] 后的最大值，1 为全开。

| 噪声种子 | 任务原文 | 左手开爪、拿蓝块并放至绿块右侧 | 仅打开左爪并保持 |
|---|---:|---:|---:|
| 56 | 0.00351 | 0.00335 | 0.00323 |
| 57 | 0.00386 | 0.00433 | 0.00442 |
| 58 | 0.00471 | 0.00367 | 0.00418 |

三种指令经过预处理后分别为 82、101、70 个有效 token，三组编码有别。三次单独开爪逐种子复现上轮图像、token 和动作摘要。九次预测最大开度均低于 0.005。仅据首块无法判断更长时域的恢复。

## 连续重观测方案

每个条件独立复位 RoboTwin，使用原任务、配置、种子和裁判。回放相同的 448 行，逐行比对动作、规划、物理步与判定，并检查 15 个边界的三视角、物体位姿、双臂实测状态和原生命令。前缀写入 `prefix.jsonl`，新增动作单独写入 `actions.jsonl`。

在第 448 行后固定对应指令，每 32 行用该分支的新观测重新预测，依次使用种子 56 至 61。首块须与上述种子 56 的预测一致。若未提前达标，每支最多推进 192 行至第 640 行，随后停止。各支第二块开始的观测可能不同。记录每行动作结束时的左爪实测开度及每块末的方块位置和双臂末端距离。首次达到 0.5、0.8 仅描述开爪幅度。抓取和任务达标另查物体运动和原生裁判。全程不覆盖动作，不把实测值替换进原生策略输入。

当前仅完成固定帧预测。连续仿真等待无计算进程的空卡，未启动的分支不计失败。

## 复现

沿用[上轮环境与私有记录](tool-free.md#复现与证据)。`PREVIOUS_OPEN` 指向上轮的 `reopen` 目录。固定帧使用 CPU，仿真渲染才使用空卡。每支使用独立目录，运行中可在对应目录写入 STOP 阻止下一行动作。被中断的目录保留，不能作为完整结果复用。

```bash
set -eu
umask 077
mkdir -p runs
OUT=$(mktemp -d "$PWD/runs/recovery-XXXXXXXX")
export HF_HUB_OFFLINE=1 JAX_PLATFORMS=cpu OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1
CUDA_VISIBLE_DEVICES="" PYTHONPATH="${OPENPI_OVERLAY:-}" \
  "$OPENPI_PYTHON" -m experiments.phase2.recovery_controls \
  --checkpoint "$PI_CHECKPOINT" --source "$LONG_B" --objects "$OBJECTS" \
  --previous "$PREVIOUS_OPEN" --out "$OUT/controls"

for mode in recover open task; do
  pids=$(nvidia-smi -i "$FREE_GPU" --query-compute-apps=pid --format=csv,noheader)
  free=$(nvidia-smi -i "$FREE_GPU" --query-gpu=memory.free --format=csv,noheader,nounits)
  test -z "$pids" && test "$free" -gt 22000 || break
  CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES="$FREE_GPU" \
    nice -n 14 "$ROBOTWIN_PYTHON" -m experiments.phase2.recovery \
    --source "$LONG_B" --objects "$OBJECTS" --controls "$OUT/controls" \
    --checkpoint "$PI_CHECKPOINT" --mode "$mode" --out "$OUT/$mode" --sim-write
done
```

只读复核已完成的分支时去掉 `--sim-write` 和 `--checkpoint "$PI_CHECKPOINT"`，程序将重新计算汇总并与 `recovery.json` 比对。控制组的九份预测和一份汇总已通过 SHA-256 复验，私有清单摘要为 `0d4d69780bf2cd78a44dcf1db7025fedcaa477be632c996a66bccc80f2d2c7da`。两端各通过 170 项测试。
