# B01 抓空后，π0.5 会重新开爪吗？

2026-12-31 更新 · [上轮抓空回放](tool-free.md) · [Phase 2](README.md)

上轮两条上层指令分别执行 32 行，左夹爪仍闭合。可能是一个动作块不足以完成重新定位，也可能是连续更新观测后策略仍不发出开爪命令。本轮固定三个文本条件，比较首块预测和连续六块的实测开度。只做开发诊断，不计入四组正式配对。原始额度中断局仍记为未知。

## 固定帧预测

从已审计的 B01 中断记录取第 448 行末的第 14 帧。左夹爪原生命令 0.00105，实测开度 0。三路相机和原生关节向量保持一致。每个种子都用同一份初始噪声对照三种指令，表中为 32 行内左夹爪命令限幅到 [0, 1] 后的最大值，1 为全开。

| 噪声种子 | 任务原文 | 左手开爪、拿蓝块并放至绿块右侧 | 仅打开左爪并保持 |
|---|---:|---:|---:|
| 56 | 0.00351 | 0.00335 | 0.00323 |
| 57 | 0.00386 | 0.00433 | 0.00442 |
| 58 | 0.00471 | 0.00367 | 0.00418 |

三种指令经过预处理后分别为 82、101、70 个有效 token，三组编码有别。三次单独开爪逐种子复现上轮图像、token 和动作摘要。九次预测最大开度均低于 0.005。仅据首块无法判断更长时域的恢复。

### 同一行号的成功局对照

复核[纯策略成功局](language-controls.md)的 457 行。在第 416 行，蓝块中心已升至 813.28 mm。第 448 行时蓝块降至 755.01 mm，左 TCP 距蓝块 26.41 mm，左爪原生命令 0.25107，实测开度 0.34912。抓空局同一行左 TCP 距蓝块 107.74 mm。

成功局从该帧再执行 9 行即达标，实测开度升至 0.54634。为避免依赖终止后没有执行的预测，只比较各次预测前 9 行的最大左爪命令。

| 噪声种子 | 任务原文 | 蓝块恢复 | 仅打开左爪 |
|---|---:|---:|---:|
| 56 | 0.88102 | 0.88307 | 0.87081 |
| 57 | 0.88573 | 0.89031 | 0.88561 |
| 58 | 0.89832 | 0.90312 | 0.90029 |

任务原文与种子 56 复现原局动作摘要。其余八项仅做预测。与抓空帧不同，处于放置阶段时单独开爪也会产生明显的开爪命令。图像、关节状态、物体位置同时变化，无法把差异归因于其中某一项。两个观测来自同一初态，三组噪声不能当作三个独立场景。

## 连续重观测方案

每个条件独立复位 RoboTwin，使用原任务、配置、种子和裁判。回放相同的 448 行，逐行比对动作、规划、物理步与判定，并检查 15 个边界的三视角、物体位姿、双臂实测状态和原生命令。前缀写入 `prefix.jsonl`，新增动作单独写入 `actions.jsonl`。

在第 448 行后固定对应指令，每 32 行用该分支的新观测重新预测，依次使用种子 56 至 61。首块须与上述种子 56 的预测一致。若未提前达标，每支最多推进 192 行至第 640 行，随后停止。各支第二块开始的观测可能不同。记录每行动作结束时的左爪实测开度及每块末的方块位置和双臂末端距离。首次达到 0.5、0.8 仅描述开爪幅度。抓取和任务达标另查物体运动和原生裁判。全程不覆盖动作，不把实测值替换进原生策略输入。

### 蓝块恢复分支

12 月 30 日 23:37，明确要求左手开爪、重抓蓝块并放到绿块右侧的分支完成六块动作。第 448 行的原始状态复现至第 30,124 物理步。第 640 行到达诊断上限，累计 40,377 物理步，原生裁判未达标。停止记录为 `probe_limit`，策略进程已退出。

| 结束行 | 块内最大左爪命令 | 行末实测最大开度 | 块末实测开度 | 块末左 TCP 距蓝块 (mm) | 块末蓝块中心高度 (mm) |
|---:|---:|---:|---:|---:|---:|
| 480 | 0.00335 | 0 | 0 | 175.80 | 753.006 |
| 512 | 0.35385 | 0.10111 | 0.10111 | 46.49 | 753.006 |
| 544 | 0.37345 | 0.17380 | 0 | 110.57 | 753.006 |
| 576 | 0.40684 | 0.13850 | 0.13850 | 47.29 | 753.071 |
| 608 | 0.41570 | 0.21941 | 0 | 116.22 | 753.006 |
| 640 | 0.01345 | 0 | 0 | 47.24 | 753.006 |

持续重观测后确实出现了部分开爪。命令在第 577 行达到峰值，实测在第 578 行达到 0.21941。192 个行末读数均低于 0.5，最后回到 0。蓝块相对分叉点水平移动了 38.11 mm，六个块末的中心高度相对初值最多增加 0.065 mm。块末没有看到持续抬升，采样间隔内的瞬时接触或抬升无法据此判断。

### 队列中断与重启后复核

12 月 30 日 23:37:31 启动的单独开爪分支在复位后第一次读取左相机时遇到 `RuntimeError: cannot create buffer`。目录内没有观测帧或动作记录，队列在 23:38 以退出码 1 结束。任务原文分支未启动。两支均不计任务失败。已完成的蓝块恢复分支也出现过 Vulkan ICD 警告，现有日志无法确定缓冲区创建失败的原因。12 月 31 日 08:45 的主机重启发生在队列退出之后。

重启后保留 `recovery1`，复验固定帧的两份清单和已完成分支的 59 份文件。恢复分支清单摘要为 `43fbdde6bee8b13d130345adc130bebca5233d2eb7ecb3a06fd8296996b5b2eb`。将已复核的控制组和完整分支复制至新目录 `recovery2`，逐文件复验，再由等待程序只读复算已完成分支。09:00 起只排单独开爪和任务原文两支，启动窗口到北京时间 13:00。

另用 CPU 对蓝块恢复分支的第 14 至 19 帧分别调用 `pi05_policy.infer`，固定 `PROMPTS["recover"]` 和种子 56 至 61。用 `recovery.verify_repeat` 与各帧已存回执逐一比对，六次的图像、token 和动作摘要全部一致。复算没有派发动作。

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
# TASK_B 指向在第 457 行达标的纯策略 B01 记录
CUDA_VISIBLE_DEVICES="" PYTHONPATH="${OPENPI_OVERLAY:-}" \
  "$OPENPI_PYTHON" -m experiments.phase2.recovery_controls \
  --checkpoint "$PI_CHECKPOINT" --source "$TASK_B" --success --out "$OUT/success"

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

只读复核已完成的分支时去掉 `--sim-write` 和 `--checkpoint "$PI_CHECKPOINT"`，程序将重新计算汇总并与 `recovery.json` 比对。

### 共享实验机的空卡等待

已生成 `controls` 后，可用下列命令代替上面的手动循环。同一目录只用一种启动方式。示例允许在未来四小时内启动下一支，已启动的分支仍按自身步数和时间限制结束。

```bash
export LONG_B OBJECTS PI_CHECKPOINT OUT ROBOTWIN_ROOT ROBOTWIN_PYTHON OPENPI_PYTHON
export START_BEFORE=$(( $(date +%s) + 4 * 3600 ))
bash experiments/phase2/wait_recovery.sh --sim-write
```

脚本用 `flock` 防止同一目录的等待程序并发启动。每 45 秒检查一次，候选卡须间隔 10 秒两次均无计算进程，且剩余显存超过 22,000 MiB。检查无法替代共享服务器的资源预约。只启动一个低优先级分支。见到已有日志或目录时，仅对完整结果做只读复核，证据不全即退出。向 `$OUT/STOP` 写入标记可阻止下一支启动，在途分支单独检查各自的 STOP。三支均复核通过后生成并复验 `motion.sha256`。本机及实验机各通过 173 项测试，等待逻辑用模拟的 GPU 查询与仿真进程验证。

两组各九份预测和一份汇总已通过 SHA-256 复验。私有清单摘要如下。

- 抓空帧 `0d4d69780bf2cd78a44dcf1db7025fedcaa477be632c996a66bccc80f2d2c7da`
- 成功局 `d058ce8431ecc324c7a49ffd3609423b8e5a5cd9cd40b19e0d507adf0140e4e7`
