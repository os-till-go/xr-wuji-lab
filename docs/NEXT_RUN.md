# 12 月 28 日下一轮 · 先验连接和停止，再测双罐入盒

目标是确认**一个指令能持续执行，整局停止后不会再推进新动作**。当前使用 XR Brain 直控 RoboTwin，保留相同模型、评测原文、种子与原生裁判。这轮不启动 Phase 2，不连接真机。

## 12 月 28 日平台恢复更新

[平台维护与完整网关动作验证](reports/xr-core-recovery-20261228.md) 已完成。新平台代际已独立验证；历史 C04 的停止证据仍不完整。恢复入口只接续原批次未发的 C05、B02，禁止用新代际的成功证明旧局停止。

## 12 月 28 日停止核验更新

[回收时序复现与修复](reports/xr-stop-guard-20261228.md) 已加入只读核验。旧局进程退出不能补足停止回执。C04 缺少停止终态及释放证明，原局永久保留异常记录。仅在旧实例与会话已经独立核实结束、资源独占、新平台代际通过验收的情况下，才处理未发初态。

C03、C04 已各受理一次，C04 停止未确认。**暂停正式队列，禁止重发、清除 STOP 或用新实例覆盖旧端点。** 先核清旧会话、停止回执和网关释放证据。下面的正式启动示例只适用于解除阻塞后确认未发的初态。参见[位姿兼容与隔离验证](reports/xr-tcp-check-20261228.md)。

## 实验机直接运行

在实验机的项目根目录激活原有 lab 环境，沿用已配置的 `ROBOTWIN_ROOT` 和 `ROBOTWIN_PYTHON`。平台服务和仿真服务必须在同一台机器，平台只启用 `wuji-lab-sim`，地址为 `127.0.0.1:50055`。先确认没有旧队列在途、没有第二个进程占用该端口。

```bash
git pull --ff-only
git submodule update --init
python -m unittest discover -s tests
```

用夜间队列中能导入 `xrapi` 和 `cerebellum_robot` 的解释器绝对路径设置 `XR_PLATFORM_PYTHON`。若桥接模块在队列目录，把该目录加入平台可见的 PYTHONPATH。不要把 site 文件、凭据或日志提交到 GitHub。先验证导入，再只读检查上局网关。退出码非零时停止。

```bash
"${XR_PLATFORM_PYTHON:?Set the platform interpreter path}" -c 'import xrapi, cerebellum_robot.rap_transport'
"$XR_PLATFORM_PYTHON" check_rap_pair.py --gateway-only
```

解除阻塞后另行运行。将 NEXT_CASE 设置为核账后的未发初态。

```bash
python lab.py robotwin --case "${NEXT_CASE:?expected an unsent case}" --planner mplib_RRT --sim-write --continuous \
  --episode-window-s 1200 --platform-python "$XR_PLATFORM_PYTHON"
```

- 指定平台解释器时，启动器在创建运行目录前先核查唯一模拟器和网关，再做 CPU、关节及 XR 抬升检查。三路图像和双臂读数与两次诊断一致、RAP 已监听后，再核对本局平台实时连接，以及 Brain 的 `brain_simulation_target` 是否明确绑定唯一仿真。界面显示直控不代表该接口一定已启用。模式缺失时退出启动，按原定仿真直控配置恢复后另行执行未发局。
- 两次直连夹一次平台实时状态检查。两边均需健康、空闲、无控制错误。只有两侧直连正常且平台明确拒绝连接时，才按原方案有限重查，最多九组。随后再查唯一模拟器与平台 `action_status`，拒绝占用、暂停、持有、停止未知或缺字段。只读检查子进程总等待上限 240 秒。失败就退出本次启动，不请求模型，不重启动平台，不重发动作。
- 看到 `Verified direct, platform and idle gateway reads.` 和 `Submit once` 后，确认 XR 工作台只连本局，开启新的仿真专用会话。若使用 `xr-autonomous`，仅对该会话授权。按原文单发一次。脚本不替代 Brain、不录制完整录像，保留现场的录像与事件采集。
- 没有现场平台依赖时，可以省略 `--platform-python` 做本地仿真联调。此时没有平台实时检查，不能据此声称连接问题已修复。独立诊断可在模拟器空闲且已监听时用平台解释器运行 `check_rap_pair.py --strict`。

## 旧队列如何接入

[夜间队列](reports/xr-auto-20261228-night-summary.md)复用了实验机的 runtime 副本。单独 git pull 不会更新那份副本。仓库未包含现场队列和 xrapi 的实现。

1. 让队列用上面的命令创建每局唯一的 RAP 实例。不要同时启动旧服务或重复发送任务。若继续在站点组装副本，先调用 `sim_budget.stage` 与 `monitor(..., episode_s=1200, require_platform=True)`，保留本版本的监听、预检、停止及单局目录逻辑。自定义录像钩子需单独核验，禁止直接覆盖整个 worker。
2. 看到本局 `reset_verified`、`rap_listening`、`platform_verified` 且没有 `STOP` 后再创建会话。验证权限回读，提交前再取一次空闲网关快照。建立请求记录，单发。旧的 780 秒限时如仍存在会先触发，统一按首个可用观测起 1200 秒计，平台预检与决策等待都计入。每次动作还有自己的 30 秒回执窗口，整局限时不会覆盖它。
3. 队列超时或取消时，先在本局锁住后续派发。若 RAP 已收到 Stop、停止状态不明、网关停止序号已变或已有发送意图，禁止再发 Stop。仅对明确未发的本局停止，核对仿真目标和状态，独占写入意图后调用一次。单独记录会话取消与权限恢复。
4. 已提交任务在回收前运行 `python shutdown_guard.py "$JOB" "$RUN"`，其中 JOB 是本局队列证据目录，RUN 是配套仿真目录。非零退出时保留现场。通过后还要核实本局子进程身份、唯一模拟器、最新空闲状态和停止序号一致。证据有变立即停止回收。回收后再核端口、进程和网关，分局封存，重跑不能覆盖首局。

## 观察和停止

把 `RUN` 设为启动器输出的本局绝对目录。只读查询不会向 worker 排队。

```bash
python sim_watch.py "$RUN"
```

以下命令只在要终止本局时使用。

```bash
python sim_watch.py "$RUN" --stop
```

- 本地命令创建不可复用的单局 STOP 标记。经 RAP 送达的整局 Stop 也会创建标记。收尾关闭可能触发同一停止操作。普通 IK 拒绝不触发整局停止。不要删除标记再续跑。
- 正式局在复位读数验证后启动单调计时。适配器在派发前、收到回执后检查时限，worker 在规划前后及每个物理步开始前检查。已进入的原生调用可能仍需返回，未发动作的空闲局会在下一次检查时拒绝写入。这个机制不终止 Brain 或模型计费，也不提供真机急停。
- 先看 `stop_requested`、`stop_cause`、`last` 和 `judgment`，再结合平台会话、网关和最终物理步确认停止。缺少本次判据记未知。保留 `judgment_after_stop` 和原生成功字段，停后成功不能算按时成功。写回执未知时禁止重发。

## 本轮顺序

| 顺序 | 单局 | 看什么 |
|---|---|---|
| 1 | C03 | 首次抬升前后对照三视角，确认红罐是否随夹爪移动，滑落后是否重新定位 |
| 2 | C04 | 记录搬运路径、罐体滑落时刻、夹爪是否挂到盒沿及盒体是否侧翻 |
| 3 | C05 | 区分空合与实际持物。保留抬升前后帧及开度，不能只靠手臂到位判成功 |
| 4 | B02 | 回归曾经停后继续写入的场景。若需要主动中止验证，另开诊断局并从正式成绩排除 |

每个初态优先一局，按首局、重跑、零动作分别记账。保持原始指令，别把上述观察项写成给模型的动作提示。若未能读通平台，先查 `platform-check.jsonl`，不要反复派发。现场的 [gRPC 连接池补丁](reports/rap-loopback.patch) 依旧是候选方案。直连探测使用独立连接池，部署中的 XR 平台没有被脚本改写。复核见 [C02 同局探测](reports/rap-live-20261228.md)。
