# LLM HUD

在 AI 编程 CLI 的会话底部查看模型、工作目录、上下文和可用额度。LLM HUD 为不同客户端选择合适的接入方式，默认不启动后台进程，支持恢复原有设置。

```text
Claude · Opus high · ~/projects/example
ctx ████████░░ 82% left  5h ██░░░░░░░░ 24% used  7d ████░░░░░░ 41% used
```

`ctx` 表示上下文**剩余**比例。图形额度条表示**已用**比例。Codex 原生底栏的额度显示**剩余**比例。仅展示客户端提供的数据，各工具之间不共享额度。

[下载 2.0.2](https://github.com/codermali/llm-hud/releases/tag/v2.0.2) · [版本说明](docs/releases/2.0.2.md) · [升级指南](docs/installation.md#从-201-升级) · [文档目录](docs/README.md)

## 快速开始

**当前版本为 2.0.2。** 2.x 使用 Go 编写，发行文件可直接运行，无需安装 Go、Python 或 pip。提供 macOS、Linux 和 Windows 的 AMD64、ARM64 版本。WSL 使用 Linux 版，和目标客户端装在同一侧。

已安装过 LLM HUD 时，先用 `llm-hud --version` 查看终端正在调用的版本。请按原版本选择[从 1.3 升级](docs/installation.md#从-13-升级)、[从 2.0.0 升级](docs/installation.md#从-200-升级)或[从 2.0.1 升级](docs/installation.md#从-201-升级)。运行前确认主目录可用，尤其是自动化任务。Windows 用户也可[用 PowerShell 安装原生程序](docs/installation.md#windows-powershell)。

从 2.0.0 升级时，可以只替换程序，原有设置和恢复记录会保留。若在接入 Kiro 后添加过个人开关并重装，请查看 [Kiro 记录修复步骤](docs/recovery.md#kiro-回退)。

### 先预览，再接入

在 macOS、Linux、WSL 或 Windows Git Bash 中，完整执行下面这段命令。它只部署程序并展示样例，不改动客户端设置。示例使用默认安装目录。

```bash
(
  set -eu
  work=$(mktemp -d)
  trap 'rm -f "$work/install.sh"; rmdir "$work"' EXIT
  curl -fsSL https://github.com/codermali/llm-hud/releases/download/v2.0.2/install.sh -o "$work/install.sh"
  sh "$work/install.sh" --binary-only
  hud="$HOME/.local/bin/llm-hud"
  case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) hud="$hud.exe" ;; esac
  "$hud" --version
  "$hud" preview --columns 88
)
```

确认输出为 `llm-hud 2.0.2` 后，再预览配置计划。以下示例只检查 Codex，未安装 Codex 时也能预览。Windows Git Bash 保留旧脚本时请明确调用 `.exe`。

```bash
hud="$HOME/.local/bin/llm-hud"
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) hud="$hud.exe" ;; esac
"$hud" install --provider codex --dry-run
```

核对输出中的配置路径和恢复记录。确认要接入后，在同一终端执行下一组命令，再重新打开 Codex。

```bash
"$hud" install --provider codex &&
  "$hud" doctor --provider codex
```

将 `~/.local/bin` 加入 PATH 后可直接使用 `llm-hud`。把 `codex` 换成 `claude`、`agy` 或 `kiro` 即可指定其他受管客户端。这四种客户端即使尚未安装，也可预先写入配置。Kimi 只做检测。Claude 和 Antigravity 可能继续调用旧状态栏命令并传入相同的会话数据，预览会注明是否串联。

### 一次配置所有检测到的客户端

如果希望在安装时自动接入所有检测到的受管客户端，使用下面的命令。安装器会备份受管字段的原值。Kimi 只做检测。

```bash
(
  set -eu
  work=$(mktemp -d)
  trap 'rm -f "$work/install.sh"; rmdir "$work"' EXIT
  curl -fsSL https://github.com/codermali/llm-hud/releases/download/v2.0.2/install.sh -o "$work/install.sh"
  sh "$work/install.sh"
)
```

程序已安装时，只需执行 `llm-hud install`。从源码构建见[开发指南](CONTRIBUTING.md#开发环境)。

### 恢复原设置

用过 `codex-footer enable` 或 `codex-footer native` 时，先执行 `llm-hud codex-footer restore`。然后运行 `llm-hud uninstall` 恢复普通安装改动，程序和外观文件会保留。手工注册的 MCP 服务需要单独移除。发生冲突时请保留备份，按[恢复指南](docs/recovery.md)处理。

## 客户端支持

| 客户端 | 默认行为 | 可用信息 |
| --- | --- | --- |
| Claude Code | 配置 `statusLine` 命令 | 模型与推理强度、目录、上下文、5 小时与 7 天额度、网关支出比例、本机观测时长 |
| Codex CLI | 配置原生 `tui.status_line` | 模型、目录、上下文与可用额度。可选会话内图形底栏和独立额度面板 |
| Antigravity CLI（`agy`） | 配置 `statusLine` 命令 | 模型与推理强度、目录、上下文、当前模型的比例或计数额度 |
| Kiro CLI（`kiro-cli`） | 开启原生用量字段 | 套餐用量、剩余 Credits 和会话 Credits |
| Kimi Code CLI（`kimi`） | 只检测，保留内置工具栏 | 用 `/usage` 查看会话用量。使用 API Key 且没有订阅套餐时，[套餐额度不适用](docs/compatibility.md#kimi-code-cli) |

账号、套餐和会话状态决定可见字段。首轮响应前可能没有上下文或额度，只显示周额度也可能是正常情况。Claude 图形条上的 `·8m` 表示本机约八分钟前见过相同读数，`↻ pending` 表示已过重置时间，正在等待新数据。

[核对各客户端的额度读数](docs/compatibility.md#在自己的账号上核对额度) · [查看版本、字段说明及实测范围](docs/compatibility.md)

## 预览和诊断

预览外观、检查所有可用客户端的配置计划或导出脱敏诊断。

```bash
llm-hud install --dry-run
llm-hud preview --columns 88
llm-hud doctor --json
```

[安装预览](docs/installation.md#预览客户端配置)不会写入设置。无需登录即可[试调字段、顺序、密度和颜色](docs/appearance.md)。[JSON 诊断](docs/compatibility.md#机器可读诊断)适合脚本和问题报告。

## 常用操作

| 目的 | 命令 |
| --- | --- |
| 检查 CLI 版本、配置和恢复记录 | `llm-hud doctor` |
| 本机诊断并回放样本 | `llm-hud doctor --live`，可加 `--provider codex` 限定工具 |
| 通过客户端查询可读额度窗口数 | `llm-hud doctor --quota`，可选 `--provider codex` 或 `--provider agy` |
| 查看工具与能力 | `llm-hud providers` |
| 重新配置已检测工具 | `llm-hud install` |
| 只配置 Claude | `llm-hud install --provider claude` |
| 只恢复 Codex 原生字段 | `llm-hud uninstall --provider codex` |
| 恢复 Codex 图形底栏切换前的选择 | `llm-hud codex-footer restore` |
| 撤销普通安装写入的客户端设置 | `llm-hud uninstall` |
| 按需读取 Codex 额度 | `llm-hud watch codex --once --no-color` |
| 查看帮助或版本 | `llm-hud --help`、`llm-hud --version` |

只接入部分客户端时，建议给 `doctor` 加上对应的 `--provider`。不带参数的全局检查也会报告已安装但尚未接入的工具。若要判断哪些设置还能撤回，请查看 [`doctor --json` 的 `recovery_status`](docs/compatibility.md#201-的恢复状态)。

## Codex 的两种可选图形显示

- **会话内**　使用 `llm-hud codex-footer enable` 启用，`llm-hud codex-footer native` 切回原生，`llm-hud codex-footer restore` 恢复原选择。切换后重启 Codex。支持 MCP 状态栏的 Codex 可直接显示当前线程的上下文和默认额度组。[启用与移除步骤](docs/compatibility.md#可选的会话内图形底栏)
- **独立终端**　运行 `llm-hud watch codex`，由本地 Codex App Server 读取当前账号的额度组。默认每 30 秒刷新，可用 `--interval 10` 调整，按 Ctrl-C 退出。多个额度组会分块显示。

## 配置与恢复

默认程序位于 `~/.local/bin/llm-hud`，恢复记录位于 `~/.config/llm-hud/providers`，被替换的旧程序会保存在 `~/.local/share/llm-hud/go-backups`。普通安装不会注册或修改 MCP 服务。

- [调整字段、顺序、密度和颜色](docs/appearance.md)
- [配置路径、客户端差异及限制](docs/compatibility.md)
- [冲突排查、恢复与完整移除](docs/recovery.md)
- [指定版本、源码安装与环境变量](docs/installation.md)

## 开发与维护

项目遵循语义化版本。参阅[构建与测试](CONTRIBUTING.md)、[版本验证与覆盖率](docs/verification.md)和[升级约定与发布流程](docs/maintainers.md)。提交 [Issue](https://github.com/codermali/llm-hud/issues) 时请附系统、架构、LLM HUD 和各 CLI 版本，以及 `llm-hud doctor --json` 输出。

> 本项目完全由大模型开发。代码、测试与文档由 Anthropic Claude、OpenAI Codex 和 Google Antigravity（Gemini）共同编写，人类维护者负责提出需求、审查结果与发布决策。

## 许可证

本项目使用 [MIT License](LICENSE)。Go 发行目录包含 `NOTICE.txt`。旧版 Python 代码保留在 [legacy/v1](legacy/v1)，用于跨版本回归测试，其中包含 [Tomli 许可证](legacy/v1/src/llm_hud/_vendor/tomli/LICENSE)。
