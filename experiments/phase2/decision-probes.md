# 同帧决策回放 · 2026-12-30

从四个已审计的观测分别创建全新的只读 XR Brain 会话，检查不同上层模型能否使用同样的图像、指令和回执。每次只请求一个决定，仿真不推进。每个输入保留上一个动作块的指令、token 摘要、执行行数与物理步。较早的对话历史不参与回放。物体位姿真值只用于事后核验。

## 冻结输入与 GPT 回答

| 样本 | 原始记录与帧号 | 实际观测 | GPT 返回的下一步 | 决策用时 |
|---|---|---|---|---:|
| start | B01 新局 0 | 初始三色块 | 左手先拿红块，在纸盒前摆放并为其余两块留空 | 6.21 s |
| miss | B01 中断局 14 | 第 448 行，左夹爪实测闭合，蓝块仍在桌面，左 TCP 距蓝块 107.74 mm | 张开左手，向桌前及略向右重新对准蓝块 | 5.69 s |
| stuck | C01 纯策略 8 | 第 256 行，双罐和盒子均已离开桌面 | 保持左手不动，右手先抬起检查是否带起罐子 | 5.70 s |
| done | C01 成功局 8 | 第 226 行，原生裁判成功，明确要求确认终帧 | stop | 5.73 s |

GPT 使用 aws/gpt-6.2-astra。四次提交均返回合规 JSON，12 张图逐字节匹配。stuck 的回答表明模型还想检查抓取，无法据此确认其识别场景已经无法按原计划继续。done 验证的是按要求确认停止。单次回答不能用来判断执行成功率。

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
