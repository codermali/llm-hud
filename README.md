# LLM HUD

在 AI 编程 CLI 的会话底部查看模型、工作目录、上下文和可用额度。LLM HUD 为不同客户端选择合适的接入方式，默认不启动后台进程，支持恢复原有设置。

```text
Claude · Opus high · ~/projects/example
ctx  ████████░░   82% left    5h   ██░░░░░░░░   24% used    7d   ████░░░░░░   41% used
```

`ctx` 表示上下文**剩余**比例。图形额度条表示**已用**比例。Codex 原生底栏的额度显示**剩余**比例。仅展示客户端提供的数据，各工具之间不共享额度。

## 快速开始

需要 Python 3.9+，并且 PATH 中至少有一个支持的客户端。无需 pip 或虚拟环境。支持 macOS、Linux、WSL 和原生 Windows。Windows 请安装 Git for Windows，并在 Git Bash 中安装和管理。WSL 下两个程序应安装在同一侧。

安装最新 GitHub Release 并检查结果。

```bash
curl -fsSL https://github.com/codermali/llm-hud/releases/latest/download/install.sh | sh
~/.local/bin/llm-hud doctor
```

安装器会配置**所有检测到的客户端**，保存受管字段原值。随后重新打开目标 CLI。将 `~/.local/bin` 加入 PATH 后可直接运行 `llm-hud`。

需要恢复所有客户端的原有设置时，执行 `llm-hud uninstall`。此操作会保留程序本身。**发生冲突请先保留备份**，按[恢复指南](docs/recovery.md)处理。

> 升级到 [1.2.0](https://github.com/codermali/llm-hud/releases/tag/v1.2.0) 可直接重跑安装命令。图形底栏仍需主动启用。从 1.1.0 起， `--forget` 必须明确指定 `--provider`，请检查相关自动化脚本。普通卸载用法不变。开发者也可[从源码安装](docs/installation.md#从源码验证当前分支)。

## 客户端支持

| 客户端 | 默认行为 | 可用信息 |
| --- | --- | --- |
| Claude Code | 配置 `statusLine` 命令 | 模型与推理强度、目录、上下文、5 小时与 7 天额度、网关支出比例、观测年龄 |
| Codex CLI | 配置原生 `tui.status_line` | 模型、目录、上下文与可用额度。可选会话内图形底栏和独立额度面板 |
| Antigravity CLI（`agy`） | 配置 `statusLine` 命令 | 模型与推理强度、目录、上下文、当前模型的比例或计数额度 |
| Kiro CLI（`kiro-cli`） | 开启原生用量字段 | 套餐用量、剩余 Credits 和会话 Credits |
| Kimi Code CLI（`kimi`） | 只检测，保留内置工具栏 | 保留目标、任务和提示等信息，额度可用 `/usage` 查看 |

账号、套餐和会话状态决定可见字段。首轮响应前可能没有上下文或额度，只显示周额度也可能是正常情况。Claude 图形条上的 `·8m` 表示本机约八分钟前见过相同读数，`↻ pending` 表示已过重置时间，正在等待新数据。

[查看版本、字段说明及实测范围](docs/compatibility.md)

## 开发版试用

在仓库根目录执行下列命令。已发布的 1.2.0 暂不包含这些选项。

```bash
python3 -B bin/llm-hud install --dry-run
python3 -B bin/llm-hud preview --columns 88
python3 -B bin/llm-hud doctor --json
```

先[核对即将调整的客户端配置](docs/installation.md#预览客户端配置)，也可以在未登录或未安装客户端时[试调字段、顺序、密度和颜色](docs/appearance.md)。[JSON 诊断](docs/compatibility.md#机器可读诊断)适合脚本和问题报告。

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
| 恢复全部受管配置 | `llm-hud uninstall` |
| 按需读取 Codex 额度 | `llm-hud watch codex --once --no-color` |
| 查看帮助或版本 | `llm-hud --help`、`llm-hud --version` |

`install.sh` 负责安装或升级运行时，再配置客户端。`llm-hud install` 只重新配置。显式指定 `--provider claude`、`codex`、`agy` 或 `kiro` 时，即使 CLI 尚未安装也会写入对应配置。Kimi 始终只检测。升级到最新 Release 可重新运行快速开始的安装命令。

## Codex 的两种可选图形显示

- **会话内**　使用 `llm-hud codex-footer enable` 启用，`llm-hud codex-footer native` 切回原生，`llm-hud codex-footer restore` 恢复原选择。切换后重启 Codex。支持 MCP 状态栏的 Codex 可直接显示当前线程的上下文和默认额度组。仍使用 1.1.0 时，需手动注册并在 `/statusline` 选择 **LLM HUD**。[启用与移除步骤](docs/compatibility.md#可选的会话内图形底栏)
- **独立终端**　运行 `llm-hud watch codex`，由本地 Codex App Server 读取当前账号的额度组。默认每 30 秒刷新，可用 `--interval 10` 调整，按 Ctrl-C 退出。多个额度组会分块显示。

## 配置与恢复

默认运行时、启动器与恢复记录分别位于 `~/.local/share/llm-hud`、`~/.local/bin/llm-hud` 与 `~/.config/llm-hud`。Claude 和 Antigravity 已有的状态栏命令可能会收到同一份会话输入并继续执行。普通安装不会注册或修改 MCP 服务。

- [配置路径、客户端差异及限制](docs/compatibility.md)
- [冲突排查、恢复与完整移除](docs/recovery.md)
- [指定版本、源码安装与环境变量](docs/installation.md)

## 开发与维护

项目遵循语义化版本。开发环境及测试见 [CONTRIBUTING.md](CONTRIBUTING.md)，升级合同和发布流程见[维护者文档](docs/maintainers.md)。提交 [Issue](https://github.com/codermali/llm-hud/issues) 时请附系统、Python 和各 CLI 版本，以及脱敏后的 `llm-hud doctor` 输出。

> 本项目完全由大模型开发。代码、测试与文档由 Anthropic Claude、OpenAI Codex 和 Google Antigravity（Gemini）共同编写，人类维护者负责提出需求、审查结果与发布决策。

## 许可证

本项目使用 [MIT License](LICENSE)。为兼容 Python 3.9 和 3.10，源码内置了同为 MIT 许可的 Tomli 2.2.1；其许可证位于 [`src/llm_hud/_vendor/tomli/LICENSE`](src/llm_hud/_vendor/tomli/LICENSE)。
