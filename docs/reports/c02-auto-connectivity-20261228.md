# C02 Auto Execute 复测与平台连通性复核

2026-12-28 · RoboTwin place_cans_plasticbox · demo_randomized · seed 100002 · 原生步限 800。两次独立启动均在首写前结束，新增有效操作局 0。首局原生未成功的判定保留。

| 观测 | 第一次 | 第二次 |
|---|---:|---:|
| 队列耗时（秒） | 88.6 | 89.6 |
| 工具调用 / 报错 | 16 / 5 | 11 / 5 |
| RAP、pipeline 写入合计 | 0 | 0 |
| 目标 / 判据 / 物理步 | 0 / 0 / 0 | 0 / 0 / 0 |
| SHA256 通过（文件） | 236 | 236 |

每次均独立建局、零步复核、两次网关检查通过、自动执行许可回读、指令单发 accepted。两次均有工具用法错误和连接拒绝，正常结束会话，未超时，无未知回执。收尾无阻塞，队列报告 TERM 后仍见 PID，复查时进程均消失，监听和计算资源已释放。

## 第二次的时间差

以单发为零点。队列所在主机在约 −2 秒开始观察到监听，+17 秒平台 rap status 报连接被拒，+37 秒会话结束，+38 秒监听消失，+39 秒子进程进入 Z，等待状态 0。监听每秒采样一次，可能漏掉短暂变化。现有证据不能确定平台连接失败的根因。下轮在平台实际调用端与队列端同时采样只读 Describe，比较端点、网络命名空间是否相同和首次响应时间，再决定是否需要调整就绪检查。写操作仍按独占意图单发。

复核方法（Linux，只读）。用本局子进程的 stat 和本机 TCP 表，以下为脱敏重用版，传入已核对的服务 PID 和端口。仅观察 IPv4 监听，不主动连接。

```python
import time
from pathlib import Path

import sys
pid, port = map(int, sys.argv[1:])
proc = Path(f"/proc/{pid}")
assert b"rap.server" in (proc / "cmdline").read_bytes()
with open("listener.tsv", "x") as log:
    previous = None
    while proc.exists():
        try:
            fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        except FileNotFoundError:
            break
        listening = any(row.split()[1].endswith(":"+format(port,"04X")) and row.split()[3] == "0A"
                        for row in Path("/proc/net/tcp").read_text().splitlines()[1:])
        state = (fields[0] == "Z", listening)
        if state != previous:
            print(time.strftime("%T"), "zombie", state[0], "listen", listening,
                  "wait_status", fields[49], file=log, flush=True)
            previous = state
        if state[0]:
            break
        time.sleep(1)
```

## 目标记录与物理步

运行 `python audit_target_steps.py <已封存的单局证据目录>`。用下一条目标起点减本条起点，末条用轨迹终点收口。先核轨迹连续和原生判据边界。零增量只表明两个边界之间没有记录到物理推进，不能单独据此认定 IK 失败。两次零写入均排除在下表外。

| 既有局 | 目标记录 | 零增量 | 最长连续零增量 | 物理步 | 原生成功 |
|---|---:|---:|---:|---:|---|
| C01 成功局 | 12 | 0 | 0 | 9653 | 是 |
| C02 首局 | 30 | 11 | 4 | 19218 | 否 |
| C03 有写入局 | 9 | 1 | 1 | 7933 | 否 |
| C04 有写入局 | 43 | 7 | 3 | 18451 | 否 |
| C05 有写入局 | 8 | 1 | 1 | 8201 | 否 |
| B04 成功局 | 42 | 11 | 7 | 19145 | 是 |

C02 首局的 11 条中右臂占 10 条。B04 连续 7 条零增量后仍成功，直接按连续次数截断会误停该局。C02 首局末条判据仅用 19/800 步，先前报告中“耗在右臂连续重试”的表述应限于尝试成本，原生步限仍有余量。后续可按工具回执区分 IK 无解与未达目标，再统计恢复情况。
