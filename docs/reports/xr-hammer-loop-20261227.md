# XR 单局复核｜锤击方块

2026-12-27 · 固定任务 beat_block_hammer · demo_clean · seed 0

## 03:36｜执行前

上局的首个 move_eef 在规划返回后被拒，记录为环境 0 步、物理 0 步。[原始问题定位](xr-brain-robotwin-20261227.md)。

复核原生规划代码，MplibPlanner 自带 plan_step_lim，CuroboPlanner 可以返回有效轨迹但缺少该成员。两种规划器均按 4 ms 采样。新增 [sim_budget.py](../../sim_budget.py) 在独立导入目录复制固定版 RAP 包，只替换仿真 worker 的一个长度校验。保留显式正整数原生上限。仅识别到 CuroboPlanner 且没有上限时，应用本地仿真上限 2500 个采样点，对应 10 秒。空路径、未知类型且无上限、无效上限、超限均被拒绝。长度限制约束规划输出，末端保持和反馈等待另计。任务本身仍由原生环境裁判。

[lab.py](../../lab.py) 的 robotwin 子命令增加可选参数 `--curobo-budget`，在本次运行目录启用独立包。用 `--dry-run` 检查原生任务和启动参数。仿真写入仍需 `--sim-write`。若要使用 [sim_episode.py](../../sim_episode.py) 的直接回环，采用独立 Python 进程，不需要先启动另一个服务器。它只创建本进程的仿真后端和动态回环端口。

## 回环接口

在隔离环境里，调用方把已有授权视觉决策函数作为 decide 传入。图像、关节状态与历史记录只传给本次指定的函数。平台路由和授权信息留在站点侧。

```python
import asyncio
from sim_episode import run


def episode(root, python, fresh_folder, decide):
    return asyncio.run(run(root, python, fresh_folder, decide, seed=0,
                           limit=6, curobo_budget=True))
```

| 环节 | 输入与输出 |
| --- | --- |
| RAP Read | 一次读取两个手臂的实测世界系状态和头部 PNG，下一次读取在写回执后 |
| decide(png, arms, history) | 返回一次工具操作。translate 提供 arm、operation、delta（三个米制分量，总长度不超过 0.15 m），保持姿态。grip 提供 arm、operation、opening（0 至 1）。arm 为 left 或 right |
| 工具与 RAP Write | 先保存调用意图，再从实测姿态计算目标。匹配 Describe 暴露的命名，位移送到 arm.left 或 arm.right，开合送到 hand.gripper.left 或 hand.gripper.right。每轮只有一个写入 ID。逐次保留流式回执 |
| 环境 | 用同一局的环境编号、步号、物理步、成功标志、原生评分与终局标志验收。写操作成功但物理步不增时停止。遇到写入不明保留目录，只核账。决策次数上限与环境终局分开登记 |

## 离线验收

使用固定子模块及项目虚拟环境运行 `python -m unittest discover -s tests`，共 12 项通过。覆盖路径边界、加载目录隔离、末端目标位移、非有限量、写入超时和得分口径。另用替身后端与真实 RAP 回环串通 describe、read、write、score，手臂和夹爪分别通过一次。替身回执与仿真成绩分列。

## 12:35 实局回执复核

04:09 的独立仿真局中，首个 arm.right / move_eef 的同一操作依次返回 accepted 和 failed，错误为 right planning failed: Fail。final.json 记录 simulation_step 和 physics_step 均为 0，success=false，done=false。驱动取得环境评分并退出，任务未成功。此次仅验证了失败路径。后续应先用离线可达性检查定位目标与起始姿态，再以物理步增加验收执行。原请求已结账。

本仓库 sim_episode.py 接受外部决策函数。模拟器兼容补丁仅应用于独立副本。启用 --curobo-budget 时，缺少路径上限的 CuroboPlanner 使用 2500 点上限。
