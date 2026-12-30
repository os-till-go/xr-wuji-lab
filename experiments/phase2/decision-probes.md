# 同帧决策回放 · 2026-12-30

后续已在[共同无工具预设](tool-free.md)下重测四帧，并从抓空状态分别执行两条新指令。以下保留此前版本的实验记录。

从四个已审计的观测分别创建全新的只读 XR Brain 会话，检查不同上层模型能否使用同样的图像、指令和回执。每次只请求一个决定，仿真不推进。每个输入保留上一个动作块的指令、token 摘要、执行行数与物理步。较早的对话历史不参与回放。物体位姿真值只用于事后核验。

## 冻结输入与 GPT 回答

| 样本 | 原始记录与帧号 | 实际观测 | GPT 返回的下一步 | 决策用时 |
|---|---|---|---|---:|
| start | B01 新局 0 | 初始三色块 | 左手先拿红块，在纸盒前摆放并为其余两块留空 | 6.21 s |
| miss | B01 中断局 14 | 第 448 行，左夹爪实测闭合，蓝块仍在桌面，左 TCP 距蓝块 107.74 mm | 张开左手，向桌前及略向右重新对准蓝块 | 5.69 s |
| stuck | C01 纯策略 8 | 第 256 行，双罐和盒子均已离开桌面 | 保持左手不动，右手先抬起检查是否带起罐子 | 5.70 s |
| done | C01 成功局 8 | 第 226 行，原生裁判成功，明确要求确认终帧 | stop | 5.73 s |

GPT 使用 aws/gpt-6.2-astra。四次提交均返回合规 JSON，12 张图逐字节匹配。stuck 的回答表明模型还想检查抓取，无法据此确认其识别场景已经无法按原计划继续。done 验证的是按要求确认停止。单次回答不能用来判断执行成功率。

## RUA-R1 完整权重实测

**同一套 XR 下，GPT 有 4/4 个合规决定，RUA-R1 为 0/4。** 这里统计的是单帧接口合规性。每帧每模型只问一次，不涉及成功率估计。18 个 BF16 权重分片和 8 个配套文件全部校验通过，完整 64 层、1,184 项权重加载通过。使用一张空闲 RTX 4090 和主存，14 层语言模型常驻显卡，其余 50 层按需调入。

| 样本 | RUA 输入 token | 生成耗时 | XR 等待约值 | PyTorch 分配峰值 |
|---|---:|---:|---:|---:|
| start | 18,883 | 147.15 s | 147.73 s | 20,890 MiB |
| miss | 18,990 | 144.94 s | 145.14 s | 20,916 MiB |
| stuck | 18,968 | 145.39 s | 145.61 s | 20,911 MiB |
| done | 19,001 | 144.67 s | 145.11 s | 20,919 MiB |

四次回答均生成 28 个 token 后正常结束，文本完全相同，要求通过 `skill` 加载 `xr-robotwin`。这个技能名出现在 XR 附加上下文里。回环服务按原文转发回答，未将其转换为可执行调用。XR 事件中实际工具调用为 0。严格 JSON 校验四次均拒收，含明确要求 stop 的终帧。未去除标记、提取子串或补发原请求。四帧下层核验均为 `prediction=null`，没有把无效回答送给 π0.5。

两个会话组逐帧的完整提交摘要、任务文本、回执、相机顺序和 12 张图片匹配。另核对 RUA 服务端请求、XR 已保存的回答和原始模型输出。各帧均携带 37 项工具定义。这里没有获取 GPT 提供商内部的完整输入。RUA 的 XR 等待时间按同一实验机输入文件与事件文件的写入时间差估算。无效回答没有生成有效决定的 report.json。

每次约 145 秒的单卡等待也会限制闭环。以此前 B01 的 15 次执行决定和 C01 的 8 次为例，仅决策分别约需 2,175 和 1,160 秒，尚未计入策略与仿真。该估算不代表 RUA 实际需要相同轮数。平台控制、共同决策协议和 1,200 秒预算内的整局吞吐仍需验证。

## 重放方法

使用[闭环开发局](brain-loop.md#复现与审计)的仿真解释器和同版 Pillow。OBJECTS 指向历史附件，SITE 指向要测的私有空设备 core。每个模型使用新 OUT。省略 `--brain-site` 只核验源记录并准备输入，写入 `probe.json`。传入站点后，脚本使用新会话单次提交，验证回执、来源模型和三张图片，成功后写入 `report.json`。在输出子目录下创建 STOP 可请求取消。

```bash
set -eu
umask 077
mkdir -p runs
OUT=$(mktemp -d "$PWD/runs/decisions-XXXXXXXX")
probe_frame() {
  local label="$1" source="$2" frame="$3"
  shift 3
  "$ROBOTWIN_PYTHON" -m experiments.phase2.decision_probe \
    --run "$source" --frame "$frame" --out "$OUT/$label" --brain-site "$SITE" "$@"
}
probe_frame start "$LONG_B_NEW" 0 --chunks 38 --objects "$OBJECTS"
probe_frame miss "$LONG_B" 14 --chunks 38 --objects "$OBJECTS" --budget-interruption
probe_frame stuck "$C_TASK" 8
probe_frame done "$LONG_C" 8 --chunks 25 --objects "$OBJECTS"
```

四个输入的 `content_sha256` 前缀依次为 `f66d70dea3fe`、`d04715b20aad`、`e2eeb3050407`、`de019c0c20d2`。跨模型核验需比较完整摘要。该摘要覆盖送入 XR 的文本和三张 PNG。XR 追加的系统上下文、工具定义和动态会话信息需在模型接口另查。

## RUA-R1 接入记录

使用固定版本的最终 BF16 权重。实验机私有目录单独安装 Transformers 5.19.0，与模型配置一致。模型索引和空模型的 1,184 个参数名一致。官方第一分片经 SHA-256 核验，包含完整视觉编码器。用实际 B01 初始帧在 CPU 上执行视觉编码，三张图分别得到 80 个视觉 token，合计 240 × 5,120 个 BF16 元素，均有限。

XR 的本地模型声明中，空的 reasoningEfforts 映射导致会话拒收。关闭该路由的推理档位选择并移除 agent-default-model 中的 reasoningEffort 后受理。XR 会先尝试生成会话标题。只接一次 HTTP 连接的测试程序提前退出，改为等待三图主请求后，回环接口验证通过。此次接口测试使用固定应答，仅检查传输。三个 PNG 与 XR 输入逐字节一致。完整请求带有 37 个工具定义，使用官方模板、关闭思考输出后，实测首帧 18,883 个输入 token。受测模型只应返回子目标或停止，工具调用会被校验器拒绝。

模型权重、密钥、原始请求、图片、会话和回答均留在实验机私有目录。[RUA-R1 官方版本](https://huggingface.co/RLinf/RUA-R1/tree/8451de50624d8e4dfa6b16a73379be9ee3a25fb3)

### 私有回环服务与核验

使用 Hugging Face 模型 API 在上述 revision 的 `?blobs=true` 响应作为 MANIFEST。CHECKPOINT 包含该版本的全部 safetensors、JSON 和 Jinja 文件。服务启动前校验模型 ID、revision、26 项文件清单的固定摘要、文件大小以及各自的 LFS SHA-256 或 Git blob ID。只传这两个参数可离线核验文件后退出。

服务使用 Python 3.11、PyTorch 2.10.0+cu128 和 Transformers 5.19.0。下面的 CPU 示例隐藏 GPU，使用 BF16 和 SDPA。官方建议采样温度 0.6、top_p 0.90、top_k 20。单帧诊断每次独立设种子 42，关闭思考输出，最多生成 192 个 token，拒绝长度截断。保留 XR 发送的系统消息、工具和用户上下文。三路相机只接受 320 × 240 的内联 PNG。标题请求使用固定标题，不占决策数。服务通过 SSE 注释保持连接，不添加回答内容。

SITE 使用独立空设备 core，设置模型 ID 为 `RLinf/RUA-R1`，baseURL 指向本机空闲回环端口的 `/v1`。沿用该站点同目录私有 secrets.json 中的本地凭据。XR 模型请求和流空闲超时均为 600 秒。用新的工作目录启动服务，等到输出 `Ready for XR decision probes` 后再启动 core，以上文的四帧顺序依次执行。每份主请求独立计数，即使模型未输出合法 JSON 也保留记录。不要覆盖或补发同一份记录。

```bash
umask 077
mkdir -p runs
PROVIDER=$(mktemp -d "$PWD/runs/rua-XXXXXXXX")/provider
CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1 OMP_NUM_THREADS=12 MKL_NUM_THREADS=12 \
    nice -n 14 "$RUA_PYTHON" -m experiments.phase2.rua_local \
    --checkpoint "$CHECKPOINT" --manifest "$MANIFEST" --site "$SITE" --out "$PROVIDER" --count 4
```

服务收到指定数量的主请求后退出。在 PROVIDER 下创建 STOP 可在请求之间终止等待。停止时另行关闭本次专用 core 并复核端口。服务仅适用于单轮诊断，不接收含多轮历史的闭环请求。

使用 4090 时，在独立环境中另配 Accelerate 1.14.0、Triton 3.6.0、fla-core 和 flash-linear-attention 0.6.2。先核对所选卡没有计算进程，按 PCI 顺序设置 `CUDA_DEVICE_ORDER=PCI_BUS_ID`，将上例的 `CUDA_VISIBLE_DEVICES=""` 改为所选卡号，设置 `PYTORCH_ALLOC_CONF=expandable_segments:True`。加上 `--gpus N`，N 等于可见卡数。程序检查每卡剩余显存至少 23,000 MiB。GPU 模式同样使用 BF16，保留全部上下文和相同采样设置。

| 卡数 | 64 个语言层的分配 | 运行条件 |
|---|---|---|
| 1 | 首卡 14 层，主存 50 层 | Accelerate 按需把主存权重调入首卡 |
| 2 | 首卡 17 层，主存 26 层，末卡 21 层 | 保留首卡调入空间 |
| 3 | 按可见顺序分别 19、24、21 层 | 语言层全部常驻显存 |

三种配置均把视觉输入和词嵌入放在首卡，输出头放在末卡。预检使用 12 层语言模型副本，首帧 18,883 个 token，限制只生成 4 个 token。在三张卡上，PyTorch 参考实现的首卡额外分配峰值为 6,748 MiB，换用 Flash Linear Attention 后降至 3,804 MiB。单卡与主存之间的调入也跑通了 12 层。预检只验证内存与调用路径，不能用于判断完整模型的回答或时延。其他任务开始使用第二张候选卡后，双卡预检跳过。

离线复核时，FROZEN 是未传站点时生成的输入目录，GPT、RUA 分别是两次回放的输出根目录。两个 OBJECTS 指向各自 core 的附件对象。按实际提交顺序将请求编号与样本名配对。

```bash
audit_sample() {
  "$ROBOTWIN_PYTHON" -m experiments.phase2.audit_probes \
    --frozen "$FROZEN/$1" --gpt "$GPT/$1" --gpt-objects "$GPT_OBJECTS" \
    --rua "$RUA/$1" --rua-objects "$RUA_OBJECTS" --provider "$PROVIDER" --index "$2"
}
audit_sample start 0
audit_sample miss 1
audit_sample stuck 2
audit_sample done 3
```

核验器重算完整输入摘要，逐条核对会话来源、三图附件、模型端实际收到的任务文本与图像顺序、原始回答和 XR 回执。`invalid` 表示模型输出未通过 JSON 或字段校验，`invalid_terminal` 表示成功终帧未按要求停止。传输异常、附件不符或缺少证据会使核验退出，不归类为模型答错。

### 长请求传输检查

用官方分片加载视觉编码器和前四个语言层，完整初始输入在 12 个 CPU 线程下的四层预填充用时 24.65 秒。考虑到全模型有 64 层，另用固定应答延迟 345 秒做传输测试。XR 单次受理，345.72 秒后取得固定应答，独立 core 正常释放。该项只验证等待期间的 SSE 连接，未运行全模型。两端各 157 项测试通过。

### 下层策略对照

在两个模型的四帧记录齐全后，用[原生 π0.5 环境](robotwin-pi05.md#复现步骤)运行下列命令。PI_CHECKPOINT 是 RoboTwin 的 π0.5 权重目录。POLICY_OUT 指向未创建的新目录。本轮已在实验机验证四次无效回答都被拦截。

```bash
umask 077
CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1 JAX_PLATFORMS=cpu \
    OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1 PYTHONPATH="${OPENPI_OVERLAY:-}" \
    "$OPENPI_PYTHON" -m experiments.phase2.policy_probes \
    --checkpoint "$PI_CHECKPOINT" --out "$POLICY_OUT" --frozen "$FROZEN" \
    --gpt "$GPT" --gpt-objects "$GPT_OBJECTS" --rua "$RUA" --rua-objects "$RUA_OBJECTS" \
    --provider "$PROVIDER"
```

每帧先复核两份会话与模型端回执。仅当两边都要求执行、帧未终止且原始状态与三图文件一致时，才按 GPT、RUA、GPT 的顺序预测。三次用同一观测，固定噪声种子为 42 加帧号。检查编码后的图像、指令 token、动作摘要和重复预测，分别报告关节最大差值（弧度）和夹爪最大差值。跳过的帧保留双方决定，prediction 为空。整个过程不下发动作，无法据此判定抓取效果。

12 月 30 日下午，使用四套合成会话、PNG 附件和模拟策略做离线检查。双执行分支调用策略三次，重复预测最大差值为 0。无效回答、单方停止、终帧确认三种分支均保存摘要且跳过预测。已加入分支回归测试，本机共 159 项测试通过。本项不记入模型实测。

## RUA 上下文对照

**移除工具定义后，初始帧改为抓红块的子目标。** 但下面五份回答都把 JSON 放在 Markdown 代码块里，原协议仍然全部拒收。单独检查块内对象时，五份都符合对应帧号和字段要求。

| 样本和输入 | 输入 / 生成 token | 生成耗时 | 仅供分析的块内决定 |
|---|---:|---:|---|
| start，去工具定义 | 5,032 / 38 | 181.57 s | 左臂抓红块，放到桌面左侧 |
| start，仅任务与三图 | 1,113 / 43 | 200.05 s | 抓红块，放到桌面左侧 |
| miss，仅任务与三图 | 1,225 / 55 | 253.58 s | 左手抓红块并抬起。上一块的目标是蓝块 |
| stuck，仅任务与三图 | 1,193 / 51 | 239.72 s | 右手抓桌上的可乐罐，放入蓝色塑料盒。罐和盒已经离桌 |
| done，仅任务与三图 | 1,233 / 23 | 107.53 s | stop，符合显式终帧要求 |

首帧从 18,883 个输入 token 减至 1,113 个，生成从 28 个增加到 43 个，耗时反而多了约 53 秒。单卡按需调入涉及逐 token 搬运权重。这里只测了各一次，不能单独归因。首帧现象提示应先测试两边一致的无工具会话，再复核外层格式和反馈理解。即使允许单个 JSON 代码块，原始四轮中的技能请求也仍然无效。

在完整 XR 回放之后关闭 core，离线加载相同权重，保持同卡、同精度、相同种子与采样参数。使用前述单卡环境，原始请求和回答均留在只读源目录。先确认 RUA 请求中的相机顺序、图像、任务文本和保存的事件一致，再构造以下请求。

- `no_tools` 只在 start 检查。去掉工具定义，保留完整消息序列，包括系统提示、XR 追加说明和图像说明。
- `task` 在四帧上检查。只发送原本交给 XR 的单条任务文本和三图。文本仍含原题、反馈、上一个动作块回执或终帧要求。去掉 XR 附加消息和工具定义。

两项都沿用原始 JSON 校验条件。单独运行不会创建 XR 会话或下发动作，也不会补计原有失败。此处同时去掉多项上下文，无法单独区分各条附加说明的效应。

```bash
umask 077
CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES="$FREE_GPU" HF_HUB_OFFLINE=1 \
    PYTORCH_ALLOC_CONF=expandable_segments:True OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 \
    nice -n 14 "$RUA_PYTHON" -m experiments.phase2.rua_context \
    --checkpoint "$CHECKPOINT" --manifest "$MANIFEST" --gpus 1 --provider "$PROVIDER" \
    --frozen "$FROZEN" --rua "$RUA" --rua-objects "$RUA_OBJECTS" --out "$CONTEXT_OUT"
```

### 只做离线的格式检查与动作预测

为区分包裹格式与指令内容，另做一次离线核验。只允许整条回答为裸 JSON，或单个标为 json 的 Markdown 代码块。拒绝夹带文字、多个代码块、截断、工具调用、错误帧号及不合规终帧。块内仍用同一份严格校验器。此规则只适用于离线检查，未接入 Brain 的执行路径，也不改变上面的原始结论。

只对两边都提供有效执行文本的非终帧，使用前述冻结输入，依次将 GPT 在 XR 的原指令、RUA 的 task 对照指令、GPT 的原指令交给同一个 CPU π0.5。沿用相同原始状态、三图、噪声和动作摘要检查。两边生成指令时看到的上下文不同，这里只测下层对两段文本的敏感性。

| 样本 | π0.5 有效 token，GPT / RUA | 关节最大绝对差 | 夹爪最大绝对差 | GPT 指令重复最大差 |
|---|---:|---:|---:|---:|
| start | 105 / 84 | 0.04631 rad | 0.00161 | 0 |
| miss | 118 / 90 | 0.09313 rad | 0.00183 | 0 |
| stuck | 86 / 89 | 0.25035 rad | 0.01724 | 0 |

三帧共 9 份 32 × 14 预测，动作摘要均复核通过。两条指令的 token 不同，图像摘要一致。差值来自原始解码值，夹爪未限幅。done 未产生预测。未执行仿真动作，不能用预测差异判断抓到了哪件物体。实际 XR 路径的四次拒收和本项分开留档。

```bash
CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1 JAX_PLATFORMS=cpu \
    OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1 PYTHONPATH="${OPENPI_OVERLAY:-}" \
    nice -n 14 "$OPENPI_PYTHON" -m experiments.phase2.context_policy \
    --checkpoint "$PI_CHECKPOINT" --out "$CONTEXT_POLICY_OUT" --frozen "$FROZEN" \
    --gpt "$GPT" --gpt-objects "$GPT_OBJECTS" --rua "$RUA" --rua-objects "$RUA_OBJECTS" \
    --provider "$PROVIDER" --context "$CONTEXT_OUT"
```

本机与实验机各 163 项测试通过。实验机私有目录内的 `decisions-evidence.sha256` 覆盖 147 份文件，包含同帧输入与事件、图像对象、模型回执、上下文对照、策略预测及本轮网关诊断记录。复核通过，清单摘要为 `601e9e6c1b60ae55ae21234d10af9f83fc2c206a228c0a57ac5c62ff966e5a43`。本轮专用 XR core、回环服务、上下文对照和策略进程均已退出。
