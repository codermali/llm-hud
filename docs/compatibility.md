# 客户端兼容性

[安装与使用](../README.md) · [配置路径](installation.md#客户端配置路径) · [外观与预览](appearance.md) · [恢复与排查](recovery.md) · [开发检查](../CONTRIBUTING.md)

## 支持范围

### LLM HUD 2.0.2

本版沿用五种客户端的接入方式。升级时会检查旧版 Shell 启动器的完整命令，详见[升级指南](installation.md#从-201-升级)和[启动器保护](recovery.md#升级时拒绝覆盖启动器)。

2026-12-29 发布的 [v2.0.2](https://github.com/codermali/llm-hud/releases/tag/v2.0.2) 对应提交 [ab5f458](https://github.com/codermali/llm-hud/commit/ab5f4581eeddbbad7cd5d0c26e45b47f95ab2098)。[三平台测试](https://github.com/codermali/llm-hud/actions/runs/52481808870)、[客户端兼容性检查](https://github.com/codermali/llm-hud/actions/runs/52481841163)和[发行文件试装与恢复](https://github.com/codermali/llm-hud/actions/runs/52484298865)均通过。

| 环境 | 验证结果 |
| --- | --- |
| macOS ARM64 | 托管环境验证 Claude Code 2.1.352、Codex 0.180.0、Antigravity 1.6.5、Kiro 3.14.0 和 Kimi 2.11.1 的配置、诊断与恢复。本机另测 Claude Code 2.1.358 和 Antigravity 1.6.4。Claude 和 Kimi 均连接回环服务验证终端显示，Claude 使用已初始化的临时配置。Codex 完成图形底栏切换、切回原生和配置恢复 |
| Linux AMD64 | Claude Code 2.1.358、Kimi 2.11.1 在真实终端连接回环测试服务，完成模拟对话与底栏检查 |
| Windows AMD64 | Codex 0.180.0 在 ConPTY 中通过图形底栏、原生底栏和配置恢复检查 |
| 正式发行文件 | 固定标签和 latest 入口的安装脚本一致。九个公开文件与本地构建逐字节一致。在 macOS 上试装正式包，验证从 1.3.0、2.0.0、2.0.1 升级、预览、诊断、拒绝损坏的下载、Kiro 回退及恢复原配置 |

另外三个架构完成了交叉编译和校验，未分别上机试装。[本机复查](verification.md#202-本机复查)列出了失败回滚和离线额度用例。上表的自动化检查使用隔离配置，未使用个人订阅账号。

#### 在自己的账号上核对额度

- Codex 可先运行 `llm-hud doctor --quota --provider codex` 和 `llm-hud watch codex --once`。只返回周额度时，面板应只显示 `7d`。对照同一时刻的原生底栏与图形底栏，请注意[剩余与已用的区别](#同一额度为什么显示不同)。
- Antigravity 可将 `llm-hud doctor --quota --provider agy` 的窗口数与 `agy usage` 核对，再分别查看当前模型所属组的底栏。如果查询失败，请先重试客户端自己的用量命令。诊断返回 `0 readable quota window(s)` 表示本次没读到可用窗口，不能据此推断余额为零。
- Claude Code 可用 `/usage` 核对当前套餐提供的窗口。合成输入能检查[显示与重置逻辑](verification.md#claude-code-额度逻辑)，无法验证真实套餐余额。
- Kiro 可用 `/usage` 对照底栏的用量和剩余 Credits。底栏可能将详情中的百分比取整。
- Kimi 可用 `/status` 和 `/usage` 核对会话信息。使用 API Key 且没有订阅套餐时，[无需检查套餐额度](#kimi-code-cli)。

请勿在公开问题中粘贴账号原始输出。

### LLM HUD 2.0.1

本次修复集中在配置恢复、诊断和显示，五种客户端的接入方式未变。见[升级说明](installation.md#从-200-升级)、[恢复状态字段](#201-的恢复状态)、[回归用例记录](reviews/2026-12-29-v2.0.0-fixes.md)和[测试覆盖率](verification.md#如何理解覆盖率)。

2026-12-29 发布的 [v2.0.1](https://github.com/codermali/llm-hud/releases/tag/v2.0.1) 对应提交 [1ebbf1e](https://github.com/codermali/llm-hud/commit/1ebbf1e97fd0c92de1875648d260e240bec47e9d)。[三平台测试](https://github.com/codermali/llm-hud/actions/runs/52468076468)、[四组客户端检查](https://github.com/codermali/llm-hud/actions/runs/52468096167)和[正式包安装与恢复](https://github.com/codermali/llm-hud/actions/runs/52470590036)全部通过。

| 环境 | 验证结果 |
| --- | --- |
| macOS ARM64 | 五客户端的配置、诊断、重装和恢复均通过。托管环境使用 Claude Code 2.1.352、Codex 0.180.0、Antigravity 1.6.5、Kiro 3.14.0 和 Kimi 2.11.1。本机另测 Claude Code 2.1.358 和 Antigravity 1.6.4 |
| Linux AMD64 | Claude Code 2.1.358 与 Kimi 2.11.1 的真实终端连接回环测试服务，完成本机模拟对话及底栏检查 |
| Windows AMD64 | Codex 0.180.0 在 ConPTY 中切换图形与原生底栏并恢复。Go 测试包含不依赖 Bash 的 `cmd.exe` 委托子进程清理，用就绪标记确认子进程已启动 |
| 线上发行文件 | 从公开下载入口复核全部九个文件，与本地构建逐字节一致。macOS 上验证全新安装、从 2.0.0 和 1.3.0 升级、预览、诊断、损坏下载拒绝和撤回。Kiro 记录修复后可由 1.3.0 还原，并保留个人开关 |

另三个架构的二进制已完成构建和校验，未在对应系统逐个运行。Kiro 跨版本回退场景使用临时配置和替身命令。未使用真实订阅额度作验证，`--live` 也不能证明当前用户的会话已选择图形底栏。

### LLM HUD 2.0.0

2026-12-29 对发布提交 [a0243a6](https://github.com/codermali/llm-hud/commit/a0243a632fd7a8d680bb17dbe730d63d50e02d29) 做了[跨平台测试](https://github.com/codermali/llm-hud/actions/runs/52449137083)和[四组客户端检查](https://github.com/codermali/llm-hud/actions/runs/52449185174)。所有作业通过。macOS 上的五个客户端均通过配置预览、诊断、重装和恢复检查。下表列出实际测试版本，功能起点另见历史记录。

| 客户端 | 实测版本 | 通过的检查 | 范围限制 |
| --- | --- | --- | --- |
| Claude Code | 2.1.352、2.1.358 | macOS Homebrew 版 2.1.352 验证配置和渲染。2.1.358 在 Linux 全新引导和 macOS 已初始化的临时配置下通过两轮本机流式响应与密度切换 | macOS 全新引导的网络检查遇到 HTTP 403。订阅额度用样本回放 |
| Codex CLI | 0.180.0 | 严格配置校验、App Server 接口结构。macOS 和 Windows ConPTY 均验证 MCP 图形底栏、切回原生及恢复 | 没有发起模型对话，多组额度用样本验证 |
| Antigravity CLI | 1.6.4 | 真实客户端版本探测、配置、样本渲染与恢复 | 模型切换和次数额度用样本验证 |
| Kiro CLI | 3.14.0 | 客户端读回 tui、lite 两套界面的六个用量开关 | 未逐套餐核对 Credits |
| Kimi Code CLI | 2.11.1 | Linux 和 macOS 真实终端的内置工具栏、本机模拟对话、`/status`、`/usage`、配置保留 | 未查询真实套餐余额 |

在 macOS arm64 上下载[发布工作流](https://github.com/codermali/llm-hud/actions/runs/52450039230)生成的发行文件，核对六个程序的 SHA-256 与本地构建一致。用 1.3.0 正式发行包升级到这批文件，五份恢复记录和外观设置保持原样，卸载后原配置恢复。另验证了 PATH 中没有 Python 时的预览和渲染、损坏下载被拒绝以及旧版读取新版恢复记录。

<details>
<summary>1.3.0 历史记录和各客户端功能起点</summary>

下表保留 2026-12-27 的实测基线，发布版本为 [LLM HUD 1.3.0](https://github.com/codermali/llm-hud/releases/tag/v1.3.0)。功能起点与实测版本分开记录。部分客户端只记录已验证的版本，不能据此推定最低要求。Codex MCP 底栏、Antigravity 计数额度和 Claude 网关支出从 LLM HUD 1.1.0 开始支持。

| 客户端 | 功能起点 | 验证版本 | 验证内容与边界 |
| --- | --- | --- | --- |
| Claude Code | [自定义命令 1.0.71，额度 2.1.80，终端宽度 2.1.153，网关支出 2.1.251](https://code.claude.com/docs/en/changelog) | 2.1.352、2.1.358 | Homebrew 版 2.1.352 验证配置和渲染回放。2.1.358 验证真实终端两轮本机流式响应及会话内切换显示密度。订阅额度只做样本回放 |
| Codex CLI | [原生底栏配置 0.99.0](https://github.com/openai/codex/releases/tag/rust-v0.99.0)，watch 曾验证 0.153.2，MCP 使用 0.180.0 验证 | 0.180.0 | macOS 实测账号周额度。macOS 和 Windows ConPTY 验证图形底栏自定义标题、切回原生和配置恢复。多组、过期和双窗口采用回放 |
| Antigravity CLI | 早期验证 1.5.29 | 1.6.4 | 启动界面与账号用量命令分别验证，模型切换和计数额度使用样本 |
| Kiro CLI | [会话 Credits 3.1.0](https://kiro.dev/changelog/cli/3-1/) | 3.14.0 | 客户端读回两套界面的六个开关，TUI 实测可见套餐用量和剩余 Credits。未逐套餐验证 |
| Kimi Code CLI | 内置工具栏，无额外要求 | 2.11.0、2.11.1 | Homebrew 版 2.11.0 验证工具栏配置。2.11.1 验证内置工具栏、临时工作区对话、`/status`、`/usage` 和配置保留。未查询真实套餐余额 |

[1.3.0 客户端检查记录](https://github.com/codermali/llm-hud/actions/runs/52119599723)中的四项作业均已通过。macOS 使用 Homebrew 安装五个客户端，Linux 对 Claude Code、Kimi 的公开 npm 版本运行终端测试，Windows 使用指定版本的 Codex。表中还包括本机 macOS arm64 上的实测和离线样本。

</details>

运行 `llm-hud doctor` 可检查命令、版本、用户配置和恢复记录。若能识别版本号，会检查 Claude、Codex 和 Kiro 的基础版本门槛。它不会登录、发起模型请求、读取额度、启动 MCP，或推断当前会话的最终配置。安装客户端后应重新打开会话。

### 无订阅账号时的验证范围

公开版 Claude Code 和 Kimi Code 可以使用[终端测试](../CONTRIBUTING.md#不登录也能验证的真实终端)直接验证。测试运行真实客户端和本地 HUD，由专用的本机服务返回合成的流式响应。Claude 的上下文百分比由客户端根据测试响应计算并交给状态栏。订阅账号的 5 小时、7 天窗口由服务端与登录方式决定，离线样本只能验算这些窗口的呈现。

## 本机诊断

使用 `llm-hud --version` 确认实际调用的程序。在仓库根目录可用 `./bin/llm-hud` 代替 `llm-hud`。

```bash
llm-hud doctor --provider kiro
llm-hud doctor --live
llm-hud doctor --live --provider codex
llm-hud doctor --quota --provider agy
```

`--live` 对已配置、版本检查通过的客户端做额外验证。它检查 Codex 在当前目录能否载入配置，回放本次调用版本的 MCP 资源请求和 Claude、Antigravity 的 88 列渲染样本，读取 Kiro 的实际开关，并调用受支持的 Kimi 工具栏配置验证命令。回放使用临时状态目录，不运行已有委托命令，不更改 MCP 注册。样本通过只能证明渲染器能处理输入，实际可见字段仍取决于会话、账号和客户端。

只有显式添加 `--quota` 才会额外通过 Codex App Server 或 `agy usage --json` 查询账号，可能访问网络。它包含 `--live`。文本模式报告可解析的窗口数量，JSON 模式只记录该检查的状态。过了重置点但字段仍完整的窗口也可能计入数量。当 `checks` 中 `id` 为 `quota` 的检查返回 `status: ok` 时，只能确认有可解析的数据，不能据此判断还有余额。两种模式均不打印余额、账号或原始响应，也不发起模型对话。

`[ok]` 表示对应检查通过，`[skip]` 表示客户端缺少可选检查命令，`[fail]` 表示检查失败。探测失败、指定的客户端不存在，或显式要求的实时检查没有可用目标时，会返回非零。全局 `doctor` 会检查所有检测到的客户端。未安装、未配置且没有恢复记录的客户端通常不影响结果。只接入一个工具时用 `--provider` 限定检查范围。

**版本差异**　2.0.0 可能把帮助命令执行失败误报为 `skip`。脚本若依赖某个检查，请确认其 `status` 为 `ok`。从 2.0.1 起，仅在帮助命令正常返回且缺少对应能力时报告 `skip`，探测失败、空响应或超限会报告 `fail`。

### 机器可读诊断

从 1.3.0 起支持 `doctor --json`。可与 `--provider`、`--live` 和 `--quota` 组合。诊断范围与同参数的文本模式一致。显示配置也会校验，样本回放独立使用默认样式。

```bash
llm-hud doctor --json
llm-hud doctor --provider codex --live --json
```

标准输出为单个 JSON 对象。字段 `schema` 当前为 1，`llm_hud_version` 为程序版本，`live` 和 `quota` 表示请求的检查模式。要确认某项检查是否执行，请看对应客户端的 `checks`。`healthy` 给出整体结论，`issues` 记录全局问题，如 `invalid_display_config`、`no_live_target` 或 `no_quota_target`。

`providers` 数组的每项包含 `id`、`integration`、`available`、`configured`、`version`、`minimum_version`、`healthy`、`issues` 和 `checks`。无法识别的版本为 `null`。常见问题码包括 `missing_cli`、`not_configured`、`version_probe_failed`、`version_too_old` 和 `check_failed`。2.0.1 起另有配置与恢复问题码，见下文。各检查以 `id` 和 `status` 记录，取值为 `ok`、`skip` 或 `fail`。未执行检查时数组为空。判定客户端是否存在请读取 `available`，未指定目标时缺少未配置的客户端仍可通过。

成功返回 0，健康检查失败返回 1。`--quota` 指定不支持的客户端时返回 2 并报告 `unsupported_quota`。命令行语法错误由参数解析器单独处理。JSON 省略本机路径、配置原文、客户端原始输出和额度数值。排查细节可在本机去掉 `--json` 再运行。

`integration` 描述基础接入方式。Codex 的值为 `native`，即使选中了 MCP 图形底栏也不变。查看实际用户级选择请运行 `llm-hud codex-footer status`。从 2.0.0 起，Codex 项还包含 `user_selection`（用户配置的选择）、`native_configured`（原生字段与记录匹配）、`recovery` 和 `session_verified`。本机样本回放不核实当前会话，最后一项为 `false`。自动检查会生成[兼容性报告](../CONTRIBUTING.md#兼容性报告)，分别记录安装与终端测试结果。

#### 2.0.1 的恢复状态

从 2.0.1 起，每个受管客户端在自己的 `providers[]` 条目内返回 `recovery_status`。Claude、Antigravity 和 Kiro 的条目各有一个键，依次为 `claude`、`agy`、`kiro`。Codex 同时返回 `codex` 和 `codex-footer`。Kimi 没有受管记录。原有 Codex `recovery` 数组列出当前通过只读恢复预检的类别。需要区分没有记录和暂时无法恢复时，请使用下表。无法判断的布尔值为 `null`。

| 字段 | 含义 |
| --- | --- |
| `present`、`readable` | 记录是否存在、能否读取。客户端配置本身无法解析时，读到记录也不能证明路径和格式匹配 |
| `matches` | 当前受管字段是否匹配安装记录 |
| `restorable` | 当前快照是否通过只读恢复预检。正式执行仍会复核路径和写入条件 |
| `pending` | 是否存在待处理事务日志 |
| `reason` | 见下表。先确认记录和当前配置，再决定是否重试 |

| `reason` | 含义与下一步 |
| --- | --- |
| `ready` | 受管值匹配且通过恢复预检 |
| `absent` | 未发现记录。若仍有 HUD 字段，先[检查备份路径](recovery.md#备份缺失或升级后仍是旧版) |
| `already_restored` | 配置值已恢复。确认无冲突后，可执行对应撤回命令清理剩余记录 |
| `pending` | 存在中断日志。保留日志，按[中断恢复步骤](recovery.md#配置发生冲突)处理 |
| `conflict`、`blocked` | 受管值已变或无法安全生成恢复内容。保存现场，查看本机文本诊断 |
| `blocked_by_peer` | 与同一份 Codex 配置关联的另一项操作阻止了恢复。检查两条记录，优先查看另一条的原因 |
| `invalid_path`、`unreadable` | 目标路径无法确定，或文件状态无法可靠读取。核对主目录、覆盖变量和权限 |
| `invalid_record`、`invalid_config` | 恢复记录或客户端配置未通过检查。先检查版本、路径和文件内容，避免覆盖备份 |

例如，只撤回 Codex 的原生字段后，如果用户级配置仍选中托管图形底栏，以下字段可能同时出现。示例仅摘取 Codex 条目的一部分。

```json
{
  "integration": "native",
  "user_selection": "llm-hud-mcp",
  "native_configured": false,
  "recovery": ["codex-footer"],
  "session_verified": false
}
```

若要撤回剩余的受管图形底栏，检查 `recovery_status["codex-footer"].restorable` 后执行 `llm-hud codex-footer restore`。手工注册的服务不会自动删除。

客户端的 `issues` 还可能包含 `invalid_config` 或以 `recovery_` 开头的恢复异常。未读取到配置时，原生状态请结合 `matches` 判断。诊断只静态核查旧命令的启动程序和脚本，不会运行此前的委托脚本。

## Claude Code

安装写入用户 `settings.json` 的 `statusLine`，默认位于 `~/.claude`，支持 `CLAUDE_CONFIG_DIR`。命令为 `llm-hud render claude`。保留用户已有的 `refreshInterval`，缺省时设为 30 秒。符合委托条件的原有命令使用 5 秒执行预算。成功时先显示其输出，再显示本项目的 HUD。从 2.0.1 起，HUD 将委托脚本视为一次性命令，结束时会清理它启动的同组子进程。请将需要长期运行的任务与底栏脚本分开。解除集成时恢复原值。

- 仅在已信任的工作区内执行命令。首轮响应前上下文百分比可能为空，此时隐藏 `ctx`。默认按 `COLUMNS` 减去四列及用户额外边距安排内容。从 2.0.0 起优先保留数值、方向和观测时长，空间不足时缩短或移除进度条。
- [Claude 状态栏字段](https://code.claude.com/docs/en/statusline#available-data)中，Pro、Max、Ultra 可以分别返回 5 小时或 7 天用量。配置支出上限的网关可以返回 `spend_limit`。HUD 将支出显示为 `spend` 已用百分比，超额时保留超过 100% 的读数，条形图最多填满。
- 刷新计时器只触发重绘。缓存记录本机最近见过的“百分比与重置时间”组合，每个窗口最多六组，最长保留七天。相同组合持续两分钟后变暗，`·8m` 表示本机约八分钟前见过该值。多会话、相同读数、缓存轮换或丢失都可能影响该时长。它不表示服务端最后更新时间。上下文不显示这一标记。
- 若上游直接移除过期窗口，该窗口随之消失。若仍提供旧窗口，HUD 隐去失效的数字，空间允许时标注 `↻ pending`。脚本不自行查询账号。可用 [`/usage`](https://code.claude.com/docs/en/commands) 核对。

## Codex CLI

### 原生底栏

默认只管理 `~/.codex/config.toml` 或 `$CODEX_HOME/config.toml` 的以下字段。安装把已有额外项目放在后面，卸载恢复原顺序并保留能够安全识别的新增项。

```toml
[tui]
status_line = ["model-with-reasoning", "current-dir", "five-hour-limit", "weekly-limit", "context-remaining"]
```

[原生底栏](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/tui/src/chatwidget/status_surfaces.rs)显示剩余比例。账号可能只返回周窗口。项目配置或 profile 会影响实际字段。用户基础配置里的 `tui.status_line_provider` 还可以选择其他底栏。LLM HUD 保留这个选择，并在诊断时指出覆盖。

### 可选的会话内图形底栏

#### 一条命令切换

以下命令按需选择，每次切换后重启 Codex。

```bash
llm-hud codex-footer status    # 查看用户级选择和恢复记录
llm-hud codex-footer enable    # 注册并选择图形底栏
llm-hud codex-footer native    # 切回原生，移除本工具新建的注册
llm-hud codex-footer restore   # 恢复第一次切换前的选择
```

切换只改用户基础配置。它保留原生字段列表，支持此前选择其他 MCP 底栏的用户。已存在且完全匹配的手动注册会复用并保留，同名不同配置会拒绝覆盖。状态保存在 `providers/codex-footer.json`。若手动修改了受管字段，请先检查差异。普通安装、卸载和 `--forget` 只处理原生字段的恢复记录。彻底移除程序前，请先执行 `codex-footer restore`。

在源码目录执行 `./bin/llm-hud codex-footer enable` 会绑定到 `build/` 中的可执行文件，移动源码前请先恢复。`enable` 和 `native` 会让 Codex 用临时配置检查底栏协议支持。`status` 和 `restore` 无需安装 Codex。不同 profile 可能覆盖基础选择，请在目标会话运行 `/statusline` 确认。

#### 手动注册

需要支持 [MCP 状态栏协议](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/skills/src/assets/samples/create-statusline/references/statusline.d.ts)的 Codex。先用 `llm-hud mcp --help` 检查当前安装。若 `/statusline` 中没有提供方选择器，继续使用原生底栏或下方的前台面板即可。

1. 先用 `codex mcp list` 确认 `llm-hud` 名称未被其他服务占用。若已占用，可在添加与移除命令中使用其他名称。默认托管安装在 macOS、Linux 或 WSL 中运行以下命令。

   ```bash
   codex mcp add llm-hud -- "$HOME/.local/bin/llm-hud" mcp codex
   ```

   自定义安装请替换为程序的绝对路径。Go 版在 Windows 上可以直接从 PowerShell 注册。

   ```powershell
   codex mcp add llm-hud -- "$HOME\.local\bin\llm-hud.exe" mcp codex
   ```

2. 重新打开 Codex，新建会话，执行 `/statusline`，进入 **Choose a status line provider** 并选择 **LLM HUD**。若使用 profile，请在同一 profile 下完成选择和恢复。
3. 面板优先显示数字，下一行是模型、目录和重置时间。Codex 控制布局，在行数受限时可能隐藏下一行。无数据时不猜测额度。当前版本[只提供默认 codex 额度组](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/tui/src/chatwidget/statusline_state/account.rs)。
4. 恢复时先在选择器切回 **Default status line** 或原提供方，再执行 `codex mcp remove llm-hud` 并重新打开会话。

此服务通过标准输入输出响应 Codex 的读取请求。Codex 管理进程，注册后即使切回原生底栏，Codex 仍可能启动已注册的服务。LLM HUD 只处理传入的当前快照，不写会话记录、不另开 App Server。普通 `llm-hud install` 和 `uninstall` 均不增删 MCP 注册。

### 可选的独立前台面板

```bash
llm-hud watch codex
llm-hud watch codex --interval 10
llm-hud watch codex --once --no-color
```

通过本地 [Codex App Server](https://learn.chatgpt.com/docs/app-server) 的 `account/rateLimits/read` 查询当前账号。多组分块显示，已用百分比和重置时间按组计算。未知周期显示 `primary` 或 `secondary`，不会猜测时长。目录取自运行 watch 的终端。默认间隔 30 秒，按 Ctrl-C 会一并关闭它启动的服务。此功能依赖 Codex 已登录且账号提供可读取的窗口。

### 同一额度为什么显示不同

先核实栏目含义。原生底栏显示剩余比例，图形底栏与独立面板显示已用比例。MCP 只读取当前线程快照中的默认组，`watch` 按账号读取多组。从 2.0.1 起，HUD 对同名的组显示额外标识，并在窄屏时优先留出组名空间。

对超出正常范围的输入，两条解析路径仍有差别。向 300 分钟窗口传入合成的 120% 已用时，MCP 保留 120%，`watch` 显示 100%，两者的图形条都只填满。该结果来自[边界测试](../internal/hud/hud_test.go)，不能推断真实账号会返回超额读数。

## Antigravity CLI

配置 `~/.gemini/antigravity-cli/settings.json` 中的 `statusLine`。CLI 可在保存时省略默认字段，诊断与卸载会识别等价形式。接管期间保留有效的正数 padding，使用自定义状态栏替换默认栏，旧的 `stack_with_default` 在解除时恢复。已启用的旧命令有 3.5 秒委托预算。从 2.0.1 起，HUD 在委托结束后重新判断过期。倒计时为零或等待期间已到重置点时，会隐藏上一窗口的百分比或次数。若只想使用内置指标，解除接管后可在 [Usage Indicators](https://antigravity.google/docs/settings/) 中设置。

[状态栏输入](https://antigravity.google/docs/cli/statusline/)中，Gemini 与第三方模型常用 `gemini-*` 和 `3p-*`。5h 与周窗口分别判断。模型专属窗口优先，同一周期若明确停用、缺值或归属冲突就隐藏。缺少某一周期时可以使用所属大组的共享窗口。比例换算成已用百分比，纯计数显示剩余次数，零次仍会显示。可用 [`agy usage`](https://antigravity.google/docs/cli/commands/usage/) 交叉检查。

## Kiro CLI

使用 `kiro-cli` 探测，避免把桌面 IDE 的 `kiro` 当成 CLI。在 `~/.kiro/settings/cli.json` 或有效的 `KIRO_HOME` 下设置 `chat.statusLine.tui`、`chat.statusLine.lite` 的 `usage`、`credits`、`sessionCredits`。保留日期、时间等非受管字段。套餐用量、剩余 Credits 的可见性取决于套餐，工作区 `.kiro/settings/cli.json` 可能覆盖全局设置。可在 [`/settings display`](https://kiro.dev/docs/cli/chat/settings/) 查看。

## Kimi Code CLI

LLM HUD 保留 Kimi 的内置工具栏，不修改 `tui.toml`。目前[外部命令](https://moonshotai.github.io/kimi-code/en/configuration/config-files.html)只有 300 ms，取首行输出，收到的字段不能完整覆盖内置目标、任务和提示。

使用 `/status` 查看会话信息，使用 [`/usage`](https://moonshotai.github.io/kimi-code/en/reference/slash-commands.html) 查看客户端提供的用量。**使用 API Key 且未订阅套餐时，套餐额度不适用。** 只看到会话用量和上下文属于正常情况。这些数据不能用来推算 API 账户余额或费用。

可用 `llm-hud doctor --provider kimi --live` 检查内置工具栏配置。如果当前客户端缺少这项检查命令，诊断会标为 `skip`。`doctor --quota` 仅支持 Codex 和 Antigravity。
