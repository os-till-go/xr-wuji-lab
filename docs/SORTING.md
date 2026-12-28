# 分类抓取与运动诊断

先让右臂在排序场景中执行一次可以量出来的动作。换任务会改变场景，无法自动解决规划失败。所有探针都只创建本进程的 RoboTwin 模拟器，不接真机、不调用模型。结果不能计入任务成功率。

## 1. 场景与指令

| 编号 | RoboTwin 任务 | 要做什么 | 种子（按编号顺序） | 原生步限 |
|---|---|---|---|---:|
| B01–B05 | blocks_ranking_rgb | 三个方块从左到右按红、绿、蓝排成一行 | 100000、100001、100002、100003、100004 | 1200 |
| C01–C05 | place_cans_plasticbox | 将两只罐子都放入指定塑料盒 | 100000、100002、100003、100004、100005 | 800 |

配置统一为 `demo_randomized`。在仓库根目录激活虚拟环境，先按 [SIMULATION.md](SIMULATION.md) 设置 ROBOTWIN_ROOT 和 ROBOTWIN_PYTHON。执行 `python lab.py cases` 可离线查看每局原文、摘要值和参数，来源为锁定版 HexaShell 的 `hexashell/benches/robotwin/eval_seeds.json`。不同种子的指令可能指定手侧，不要统一改写。

## 2. 一次只排查一个问题

```bash
python motion_probe.py reset --case B01
python motion_probe.py joint --case B01 --sim-write
python motion_probe.py lift --case B01 --planner mplib_RRT --sim-write
python motion_probe.py lift --case B01 --planner curobo --sim-write
```

每条命令开新局并打印本地证据目录。先看上一步记录再继续。无需先启动工作台或另一个 RAP 服务。可追加 `--dry-run` 只显示参数。写操作须指定 `--sim-write`。

1. **复位**。核对任务、seed、原生步限、非终局、零步及三张开局 PNG。若已有同初态记录，在各次探针追加 `--reference /path/to/reset_fingerprint.json`。校验 actual_seed、step_lim_actual、instruction_sha256 和 reset_camera_rgb_sha256，任一不符就拒绝动作。RGB 摘要按 uint8、HWC 形状及原始像素字节计算，键为 head、left_wrist、right_wrist。它检验画面和预期指令，不能代替物体位姿、初始关节和实际模型输入核对。
2. **关节**。右臂第一关节从读数增加 0.01 rad，绕过末端规划。若失败，查写权限、关节限制、执行回执与物理步，先别测模型。
3. **末端**。保持姿态，世界系 Z 增加 1 cm。对同一初态分别测 mplib_RRT 和 cuRobo。比较 reset.json、command.json，起点或目标不同则不可归因于规划器。cuRobo 探针自动使用独立副本的路径长度兼容检查。若仅一个通过，先用通过者联调。若都失败，复核 TCP 到规划连杆的变换、姿态、碰撞和可达性。
4. **首个模型动作复核**。如新任务的独立回环首个平移失败，确认原请求已结束，用 `python motion_probe.py replay --case B01 --from-run /path/to/diagnostic --sim-write` 在新局复查。只接受新版 sim_episode 保存的同任务、同指令、同初态、同臂首次平移。不能导入旧锤击坐标。左臂追加 `--arm left`。

探针结果看 diagnosis.json。动作通过须同时满足成功回执、物理步增加、实测移动及到位误差检查（关节 0.001 rad，末端 1 mm / 0.02 rad）。失败查 command.json、receipts.json、after.json、measured.json、final.json 和 worker.log。异常中断可能缺少部分文件，回执未知时先核查已有请求，不自动重发。

## 3. 跑完整 XR 任务

### 连续运行一局

使用实验机工作台时优先按[本轮操作单](NEXT_RUN.md)加上 `--platform-python`。下方基础命令仅校验本地模拟器。两个入口均以 `--continuous` 启用停止标记与整局时限。

先在已配置 RoboTwin 的 Linux 仿真机激活项目环境。保留现场的独立录像和 Brain 事件采集，输出目录用绝对路径。确认没有旧任务占用 50055，未确认的历史写入不要重发。

```bash
git pull --ff-only
git submodule update --init
python lab.py robotwin --case B01 --planner mplib_RRT --sim-write --continuous
```

1. 这条命令先检查端口、运行 CPU 自检，再分别在全新仿真实例上做一次右臂关节和上移 1 cm 检查。两次都通过后自动启动第三个实例跑正式局。正式实例将任务、种子、步限、三路图像摘要与双臂状态和预检记录核对。任何不匹配都会中止。没有使用模型的探针不参与计分。一次命令只启动一局，C01 另开新局。
2. 等工作台显示新模拟器在线，确认当前会话**只能控制本次 RoboTwin 模拟器**，没有接入实体设备、其他可写执行器或共享任务。若希望免逐次审批，在 XR Brain 这个会话的权限菜单中选择 **XR 自动执行**（`xr-autonomous`）。[上游说明](https://github.com/X-Square-Robot/xr-harness/blob/4156958d06ce5a6acf6c74662d5933430df7d534/xr-brain/apps/xrh/packages/xr-mcp/README.zh.md)说明它对获准的平台写入生效，权限覆盖当前会话可触达的 XR 设备。无法隔离时保留逐次确认。实验结束关闭该会话。脚本不会更改权限、模型路由或站点设置。
3. 把终端最后打印的任务原文原样发送给 Brain 一次。脚本只启动环境和记录动作，不代替 Brain 提交任务，也不接管录像。不要用六步诊断回调做完整评测。单局内禁止复位，确认新局时另用新目录。若已有现场启动脚本，确认它实际使用本次生成的 `runtime/rap`，不要再起第二个服务。

### 怎么查停在哪

另开终端运行启动器打印的 `python sim_watch.py /绝对路径/本次运行目录`。默认只读本地 `motion.jsonl` 和本局状态文件，不占用仿真通道。每次调用按 RAP 的 `action`（操作 ID）和 `request_id` 核对。Brain 工具调用编号需用平台日志另行关联。

| 最后一项 | 含义和处理 |
|---|---|
| 没有文件 | 先查端口、预检输出和 worker.log。服务启动失败时不要发送任务 |
| ready 或 reply 后没有新 dispatch | 尚未收到下一条运动。查 Brain 当前权限、是否在审批、模型请求、连接与会话终态 |
| dispatch / worker_start | 请求已交给通道或已到 worker，先查规划是否返回 |
| plan / progress / feedback | 有计划、每 100 物理步的进度、实际反馈检查点。用同一动作两次读数判断是否仍推进。主机可用内存单位 KiB，不能据此判断显存或证明内存耗尽 |
| rejected | 已确认执行计数与物理步都没改变，等回执后可换新目标。原请求不重发 |
| judgment | worker 在回传前保存原生终态。即使工具报未到位，仍应先看 success 和 done。缺判定记未知 |
| locked | 取消、通道异常或回执过晚。本局拒绝后续运动，先封存记录，勿重发或复位 |

**等待时间**　默认的 `--motion-window-s 30` 从适配器派发开始算。执行期间只允许一条动作，超过窗口的回执仍保留，但锁住后续写入。它不强制杀进程，也不会修改外层超时。通过 `pending_s` 观察尚未返回的请求。上游 [xr-preset](https://github.com/X-Square-Robot/xr-harness/blob/4156958d06ce5a6acf6c74662d5933430df7d534/xr-brain/apps/xrh/packages/xr-preset/src/index.mjs) 的 `timeoutMs` 默认 30000，实际站点可能不同。若实测正常动作接近 30 秒，先在隔离仿真站点核对 Brain、工具传输和 RAP 的实际时限。例如，确认外层 90 秒、传输 70 秒后，再用 `--motion-window-s 60` 留回传余量。worker 套接字 300 秒只是独立的收发等待上限。外层断线未必传递取消事件，若 Brain 报超时，即使本地尚未出现 locked，也要停止派发并只读核对。

### 原有手动入口

选通过的规划器启动一个全新的模拟实例。下面以 mplib_RRT 为例。

```bash
python lab.py robotwin --case B01 --planner mplib_RRT --sim-write
```

如果改用 cuRobo，换成 `--planner curobo --curobo-budget`。工作台只连接该模拟实例，在新会话中向 Brain 发送终端显示的 instruction 原文，保留首帧、三视角、目标位姿、动作回执、物理步、末态、原生判定与连续录像。启动器只提供环境和指令文本，不会自动向 Brain 提交任务，也不会自动采集完整录像。正式局需再次核对初态，探针的复位记录不能替代正式局。

先验 B01，再看 C01，确认反馈完整后扩展剩余 8 局。独立回环 `sim_episode.run(..., case="B01", pass_instruction=True)` 向外部 decide 传入 `instruction=`，仅支持最多六次平移或开合决策，适合调试，不承担完整排序评测。旧三参数回调可继续使用，需自行提供原文。旧锤击回归须明确指定 `task="beat_block_hammer", config="demo_clean", seed=0`。

## 4. 怎么对照

- 记录每局任务、模型和执行方式、版本、seed、原文摘要、三视角、机器人型号与起始状态、场景核验、动作请求数、物理步、首次达标时间、干预与停止原因。使用模拟器原生成功标记，失败和未知分别记录。
- 以首个可用观测为计时起点，单列 1200 秒内首次达标。连续模式默认从正式局复位验证后计 1200 秒，可用 `--episode-window-s` 调整诊断时限。到期拒绝新运动并在物理步边界停止推进，不会自动关闭 Brain 会话。原生步限与秒数分开。XR worker 按整次动作推进 take_action_cnt，一次动作可跨多个 4 ms 物理步。不能直接与按控制步计数的 VLA 比较步数或宣称等预算。
- 相同任务、指令和种子只说明参数对齐。实际场景、机器人或计时口径未核实时单列为工程验证。XR 大脑直控与 VLA 加监测属于不同执行路线，比较的是整套系统。验证纠偏增益还需固定同一 VLA 和控制器，只改变是否允许干预。
