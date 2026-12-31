# B01 放置前再看一次，能否改善对齐？

2026-12-31 · [上轮三支与单块放置对照](finish-recovery.md) · [Phase 2 计划](README.md)

## 仿真前冻结的比较

任务原文分支在第 640 行已抓住蓝块。第 657 行落桌受力，第 664 行松爪，到第 672 行，绿蓝前后差比原生上限多 0.812 mm。此前换用成功局的放置指令仍多 0.470 mm。可能是下降期间缺少反馈，也可能是即使提前看，现有视角和策略仍不足以修正这个落点。

选择原文组的第 648 行。此时下降已完成大半，左爪命令约 0.001，尚未开始连续张开。蓝块中心比放稳后高约 9 mm，桌面冲量仍为零。该行由已知轨迹选定，不能作为盲测。只比较以下两支，不换指令、模型、噪声种子或重观测时机。

1. **原计划**　独立复位，按记录重放至第 640 行。执行原预测的前 8 行，保存第 648 行的原生观测，再执行同一份预测的第 9 至 32 行。逐行动作、规划、逐步判定、蓝块接触记录与原文组一致，且第 672 行边界完全复现，才允许另一支继续。
2. **重新预测一次**　独立复位并复现到第 648 行，核对相机、原生状态、双臂实测、物体位姿和物理步。固定原文和种子 62，用这一帧重新预测 32 行。仅执行新预测的前 24 行，任一原生成功立即停。两支最多都到第 672 行。完整预测保留，未执行的部分不得计入运动。沿用 1,200 秒保护时限和逐行 STOP 检查。

主判据是原生裁判能否在相同的动作行预算内转为成功，另查蓝块是否落桌受力、双爪是否松开及绿蓝 y 间距。若没有松爪，不把持物时的间距减小当作放置改善。提前达标后不再推进以证明放稳。若中断或前缀漂移则记为未知。仅做一组诊断，不改平台默认的 32 行执行路径，不计入四组配对。

## 图像和原生状态如何分开检查

模拟器每行都刷新三路图像。本轮把第 648 行原有的刷新保存下来，不加一次渲染。离线核对每个视角中绿块和蓝块的可见像素，并用相机参数估算蓝块中心沿 y 移动 1 mm 对应的像素位移。分割、相机参数、真值坐标和接触仅供审计，不进入策略。

π0.5 只接收三路 RGB、14 维原生状态和任务原文。用同一个种子在 CPU 上交叉组合第 640、648 行的图像与状态，比较各自前 24 行的关节与夹爪预测。两份跨时刻的组合只做离线分析，禁止派发。核实原文预测和新预测可重复。图像变化包括手腕和机械臂运动。重新预测也重置了动作序列的起点，不能把仿真差异全部归于视觉，或将预测变化解释为看清了亚毫米误差。

## 首帧未取到的记录

12 月 31 日 18:23:02（北京时间），GPU 3 在间隔 10 秒的两次检查中均为空闲，随后启动原计划组。18:23:18 同卡出现另一个计算进程。模拟器在首次读取左腕相机时报告 `RuntimeError: cannot create buffer` 并退出。未保存任何观测帧，执行 0 行，无法据此判断策略成败。此前也有同样的[首帧错误](recovery.md#队列中断与重启后复核)，这次观察到的显存变化不足以单独确定原因。

实验机私有目录 `feedback1` 保留空分支、原始日志和退出记录。`failure.sha256` 的 SHA-256 为 `97ed6b933f30b726a3d405f0b4bea0b8f2ad51b6c060d95cf69f31a19d271f2d`。重试改用独立目录，启动前连续观察空卡至少 60 秒，运行时如有其他计算进程进入，只请求本分支停止。模型、分支条件与判据不变。

## 复现

沿用[前一轮的环境和私有记录](finish-recovery.md#复现)。`PREVIOUS` 是第 640 行检查点目录，`FINISHED` 是含 `task`、`control-task.json` 和 `finish.sha256` 的接续目录。每次仿真单独选择空闲的 `FREE_GPU`。中断时可在新分支的目录写入 STOP，旧目录和停止标记不得覆盖。原图、分割和模型回执只留在实验机。

```bash
set -eu
umask 077
mkdir -p runs
OUT=$(mktemp -d "$PWD/runs/feedback-XXXXXXXX")
(cd "$PREVIOUS" && sha256sum -c --quiet checkpoint.sha256 controls.sha256 success.sha256 motion.sha256)
(cd "$FINISHED" && sha256sum -c --quiet finish.sha256)
export HF_HUB_OFFLINE=1 JAX_PLATFORMS=cpu OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=4 MKL_NUM_THREADS=4
args=(-m experiments.phase2.placement_feedback --source "$LONG_B" --objects "$OBJECTS"
      --previous "$PREVIOUS" --finished "$FINISHED" --root "$OUT")
check_idle_gpu() {
  local pids free
  pids=$(nvidia-smi -i "$FREE_GPU" --query-compute-apps=pid --format=csv,noheader)
  free=$(nvidia-smi -i "$FREE_GPU" --query-gpu=memory.free --format=csv,noheader,nounits)
  test -z "$pids" && test "$free" -gt 22000
}
run_feedback_branch() {
  local check
  check_idle_gpu
  for ((check=0; check<12; check++)); do
    sleep 5
    check_idle_gpu
  done
  CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES="$FREE_GPU" nice -n 14 \
    "$ROBOTWIN_PYTHON" "${args[@]}" --mode "$1" --sim-write
  CUDA_VISIBLE_DEVICES="" "$ROBOTWIN_PYTHON" "${args[@]}" --mode "$1"
}
predict_feedback() {
  CUDA_VISIBLE_DEVICES="" PYTHONPATH="${OPENPI_OVERLAY:-}" nice -n 14 \
    "$OPENPI_PYTHON" "${args[@]}" --mode predict --checkpoint "$PI_CHECKPOINT"
}
CUDA_VISIBLE_DEVICES="" "$ROBOTWIN_PYTHON" "${args[@]}" --mode reference
run_feedback_branch hold
predict_feedback
run_feedback_branch replan
predict_feedback
CUDA_VISIBLE_DEVICES="" "$ROBOTWIN_PYTHON" "${args[@]}" --mode replan --out-csv "$OUT/trajectory.csv"
```

第一次 `predict_feedback` 写入原观测、只换图像、只换状态、完整新观测和新观测复算共五份预测。第二次逐个重算并核对，已有文件只读。仿真不加载模型，使用预先复算的输出。重规划分支在使用新预测前必须复现原计划组第 648 行的真实输入。两支各自保存 `feedback.json`，第 20、21、22 帧依次对应第 640、648 行和该支的停止边界。此前未拆分的原文组第 21 帧对应第 672 行。两个目录的帧号不能直接对齐。

CSV 按动作行末取样，提前达标不补行。蓝块 y、z 均减去第 648 行绿块相应的固定坐标，供两条轨迹比较。绿块只在观测边界有位置记录，不能从这个差值还原任一物理步的原生判定。受力列指行末桌面冲量是否为正。原生成功列使用实际裁判记录。
