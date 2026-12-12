# LLM HUD

LLM HUD 是面向 AI 编程 CLI 的轻量状态栏配置器：为 Claude Code 与 Antigravity CLI（`agy`）渲染用量 HUD，为 Codex CLI 与 Kiro CLI（`kiro-cli`）配置原生状态栏（并为 Codex 提供可选的前台额度 HUD），在检测到 Kimi CLI 时则保留其信息更完整的内置工具栏。

它默认不启动后台进程，也不跨工具收集或混用数据。`llm-hud watch codex` 是持续运行的前台命令，退出时会同时关闭它启动的 Codex App Server。这里的 HUD 指 CLI 会话底部的状态栏或独立终端里的额度面板，不是 iTerm2 状态栏、系统菜单栏或 Shell 提示符。

> **本项目完全由大模型开发**：全部代码、测试与文档由 Anthropic Claude、OpenAI Codex 与 Google Antigravity（Gemini）共同编写，人类维护者负责提出需求、审查结果与发布决策。

## 效果预览

Claude Code 通常显示双行 HUD：

```text
Claude · Opus high · ~/projects/example
ctx  ████████░░   82% left    5h   ██░░░░░░░░   24% used  ↻ 14:30    7d   ████░░░░░░   41% used  ↻ Fri 09:00
```

模型名后跟着当前会话的推理强度（仅在模型支持时出现）。`5h` 与 `7d` 是账号额度，条形图表示已用比例；`ctx` 是本次会话的上下文余量，条形图和百分比都表示剩余容量。上下文对所有账号都可见，额度则只对订阅账号可见。额度使用超过 70% 或上下文余量低于 30% 时变红。窄终端会自动换行或压缩路径。

Claude Code 只在收到 API 响应时刷新额度，因此数字可能停留在上一次观测。超过两分钟没有变化的窗口会转为暗色，并标出这个数值已经多久没有动过：

```text
5h   ██░░░░░░░░   24%  ↻ 14:30  ·8m    7d   ████░░░░░░   41%  ↻ Fri 09:00  ·8m
```

窗口过了重置时刻后，旧的百分比已经作废，此时显示 `--` 与 `↻ pending`，等待下一次观测：

```text
5h   ░░░░░░░░░░    --  ↻ pending    7d   ████░░░░░░   41% used  ↻ Fri 09:00
```

标记本身不发起任何网络请求，也不读取账号凭据；它只比较 Claude Code 报来的数值是否变化。因此它量的是"这个数值在本机多久没动过"，而不是 Claude 的真实观测时刻——两次观测数值恰好相同时会偏大，方向上只会把新的说成旧的。`ctx` 描述当前会话，始终是最新的，因此不参与新鲜度标记。

终端放不下整行时，会按重要性依次舍弃字段——先是重置时间，再是新鲜度标记——都舍完仍放不下，才让每个窗口独占一行。

Codex CLI 由自身渲染，LLM HUD 只选择并排列原生字段：

```text
gpt-5.6 xhigh · ~/projects/example · 5h 82% left · weekly 63% left · Context 98% left
```

Codex 的额度和上下文字段显示剩余比例。

需要和 Claude 一样的图形额度条时，可在另一个终端运行前台 HUD：

```text
Codex · GPT-5.3-Codex-Spark · ~/projects/example
5h   ██░░░░░░░░   24% used  ↻ 14:30    7d   ████░░░░░░   41% used  ↻ Fri 09:00
```

它直接读取 Codex 当前账号返回的额度组，因此恢复的 5 小时窗口会自动出现；如果账号同时返回多个额度组，面板会分块显示。

Antigravity CLI（`agy`）与 Claude Code 共用同一双行图形 HUD 渲染器（同样支持颜色阈值、重置过期 `↻ pending` 与窄终端自适应裁剪；`·8m` 本地观测新鲜度标记仅用于 Claude Code），并根据当前选用的模型自动切换展示对应的额度组（如使用 Gemini 4 Carbon 时显示 Gemini 组额度，切换到 Claude 或 GPT 模型时自动显示第三方模型组额度）：

```text
Antigravity · Gemini 4 Carbon high · ~/projects/example
ctx  ████████░░   86% left    5h   ██░░░░░░░░   24% used  ↻ 14:30    7d   █░░░░░░░░░    6% used  ↻ Mon 15:50
```

Kiro CLI（`kiro-cli`）由自身渲染底栏（默认已显示模型、推理强度、目录、分支与上下文比例），LLM HUD 为其开启默认隐藏的套餐用量百分比、剩余 Credits 与当前会话已消耗 Credits。

## 支持与要求

| 工具 | LLM HUD 的动作 | 常驻信息 | 版本要求 |
| --- | --- | --- | --- |
| Claude Code | 安装本地状态栏命令 | 模型与推理强度、目录、上下文余量、5 小时与 7 天额度、观测新鲜度 | 基础状态栏 ≥ 1.0.71；完整体验建议 ≥ 2.1.153 |
| Codex CLI | 配置原生 `[tui].status_line`；可选前台图形额度 HUD | 模型、目录、5 小时与周额度、上下文；额度组详情 | 原生状态栏 ≥ 0.99.0；前台 HUD 已用 0.153.2 验证 |
| Antigravity CLI (`agy`) | 安装本地状态栏命令 | 模型与推理强度、目录、上下文余量、按当前模型自动切换的 5 小时与 7 天额度 | 已用 1.5.29 验证 |
| Kiro CLI (`kiro-cli`) | 配置原生 `chat.statusLine.{tui,lite}` | 模型与推理强度、目录与分支、上下文、套餐用量百分比、剩余与会话 Credits | 会话 Credits ≥ 3.1.0；已用 3.10.2 验证 |
| Kimi CLI | 检测但不修改配置 | 保留 Kimi 内置工具栏信息 | LLM HUD 没有额外配置版本要求 |

运行 LLM HUD 需要 Python 3.9 或更高版本，并且至少一个受支持的 CLI 已安装且能从 `PATH` 找到。不需要 `pip` 或虚拟环境。

| 平台 | 要求 |
| --- | --- |
| macOS、Linux | 使用下面的安装命令 |
| WSL | LLM HUD 与目标 CLI 必须安装在 WSL 同一侧 |
| 原生 Windows | 安装 Git for Windows，并在 Git Bash 中执行安装和所有 `llm-hud` 管理命令；不需要 WSL |

PowerShell 和 CMD 直装目前不受支持。安装后的运行时和各 CLI 仍是原生 Windows 进程。

## 快速开始

从最新 GitHub Release 安装：

```bash
curl -fsSL https://github.com/codermali/llm-hud/releases/latest/download/install.sh | sh
```

安装器会下载与该安装脚本同版本的源码包和 SHA-256 清单，将版本化运行时安装到 `~/.local/share/llm-hud`，在 `~/.local/bin/llm-hud` 创建启动器，然后配置检测到的工具。

安装后执行：

```bash
~/.local/bin/llm-hud doctor
```

如果 `~/.local/bin` 已在 `PATH` 中，也可以直接运行 `llm-hud doctor`。安装器会在需要时打印 PATH 配置提示。`doctor` 会检查各工具的 `--version` 是否能正常执行以及相应集成是否已配置，但不会强制校验上表中的最低版本。

最后重新打开或刷新目标 CLI 会话。Claude 配额数据由 Claude Code 提供，仅在 Pro/Max 订阅账户首次收到响应后出现；没有配额数据时 HUD 显示模型、目录和 `ctx` 上下文条。用量详情请使用 Claude Code 的 [`/usage`](https://code.claude.com/docs/en/commands)。

Codex 的图形额度 HUD 是可选功能，可随时在独立终端启动：

```bash
llm-hud watch codex
```

它默认每 30 秒刷新；按 `Ctrl-C` 退出，不会留下后台进程。Codex 会话底部的原生状态栏不受影响。

## 它会修改什么

- Claude Code：配置用户 `settings.json` 中的 `statusLine`，并保留安装前的值以便恢复。设置了 `CLAUDE_CONFIG_DIR` 时使用该目录。没有 `statusLine.refreshInterval` 时 Claude Code 只在会话事件后重绘状态栏，因此安装会补上 30 秒的默认值；你自己设过的值不会被覆盖，卸载时一并还原。
- Codex CLI：保守修改用户 `config.toml` 中的 `[tui].status_line`，并保存原字段。设置了 `CODEX_HOME` 时使用该目录。
- Codex 前台 HUD：不修改配置；运行期间启动 `codex app-server`，通过其本地 stdio 协议读取当前账号额度，退出时关闭。
- Antigravity CLI：配置 `~/.gemini/antigravity-cli/settings.json` 中的 `statusLine`，兼容其启动自动规范化（裁剪默认字段），并保留安装前配置以便恢复。
- Kiro CLI：保守开启 `~/.kiro/settings/cli.json`（按 Kiro 规则支持 `KIRO_HOME`）中 `chat.statusLine.tui` 与 `chat.statusLine.lite` 的 `usage`、`credits` 和 `sessionCredits` 字段，保留其余配置。
- Kimi CLI：不修改配置，继续使用 Kimi 自带的底部工具栏。
- LLM HUD：默认将运行时、启动器和恢复状态分别保存在 `~/.local/share/llm-hud`、`~/.local/bin/llm-hud` 和 `~/.config/llm-hud`（后者存放恢复状态与观测缓存）。

默认 Release 安装会校验下载包的 SHA-256。运行时完成复制和验证后才会切换；运行时安装或激活阶段失败时会保留更新前的版本。随后各 provider 逐个配置，这一阶段不是跨 provider 的整体事务：如果其中一个失败，先前已经成功的配置会保留，安装命令返回非零状态。

LLM HUD 会在提交 provider 配置前再次检查可观察到的外部修改，检测到配置被同时修改时会拒绝覆盖。请避免在执行配置命令时用其他程序编辑同一文件；更完整的并发边界见[维护者文档](docs/maintainers.md#provider-配置安全)。

## 常用操作

`install.sh` 与 `llm-hud install` 的含义不同：前者安装或更新 LLM HUD 运行时，并在最后配置检测到的工具；后者只配置或重新配置 provider，不安装或更新程序。

| 目的 | 命令 |
| --- | --- |
| 检查工具与集成状态 | `llm-hud doctor` |
| 查看受支持工具与检测状态 | `llm-hud providers` |
| 重新配置所有已检测工具 | `llm-hud install` |
| 配置一个工具 | `llm-hud install --provider claude`（或 `codex`、`agy`、`kiro`） |
| 实时查看 Codex 图形额度 | `llm-hud watch codex` |
| 只打印一次 Codex 额度 | `llm-hud watch codex --once` |
| 更新到最新 Release | 重新运行快速开始中的安装命令 |
| 恢复接入前的 provider 配置 | `llm-hud uninstall` |
| 只恢复一个 provider | `llm-hud uninstall --provider claude`（或 `codex`、`agy`、`kiro`） |
| 查看帮助或版本 | `llm-hud --help`、`llm-hud --version` |

对托管配置型工具（`claude`、`codex`、`agy`、`kiro`）显式指定 `--provider` 时，即使对应 CLI 未被检测到，`llm-hud install` 也会照常写入该工具的配置文件，便于提前配置；`kimi` 仅做命令检测而不写配置文件；不带 `--provider` 的 `llm-hud install` 只配置已检测到的工具。

`llm-hud uninstall` 的含义是解除集成：它恢复各 provider 接入前的配置，但不删除 LLM HUD 启动器、运行时或状态目录。当前没有完整删除程序的单一命令；如需彻底移除，请先执行 `llm-hud uninstall` 并确认各 provider 配置已恢复，再按安装方式清理文件：

- **默认托管安装**：删除 `~/.local/bin/llm-hud` 启动器文件、含 `.llm-hud-install-root` 标记的 `~/.local/share/llm-hud` 运行时目录，以及 `~/.config/llm-hud` 状态目录。
- **自定义路径安装**：只删除 `${LLM_HUD_BIN_DIR}/llm-hud` 这一个启动器文件（切勿删除可能与其他程序共用的整个 `LLM_HUD_BIN_DIR`）和实际的 `LLM_HUD_STATE_DIR` 状态目录；对于 `LLM_HUD_INSTALL_DIR`，**仅当它是包含 `.llm-hud-install-root` 标记文件的独立托管运行时目录时才可删除**——若你将 `LLM_HUD_INSTALL_DIR` 直接指向了本地 Git 源码检出目录（源码模式不会写入该标记），**切勿删除该目录**，否则会连同源码仓库与目录内的个人文件一并删除。

## 工具行为与已知限制

### Claude Code

Claude Code 把状态栏 JSON 交给 `llm-hud render claude`，LLM HUD 在本地读取模型与推理强度、工作目录、`context_window` 上下文余量和可用的 `rate_limits` 窗口（并维护本地观测新鲜度缓存），不调用 provider API。两个额度窗口可能单独缺失，此时只显示存在的窗口。

如果安装前已有非自身的自定义状态栏命令，LLM HUD 会保留其配置并尝试委托原命令（带单层递归保护，避免外部包装脚本回调自身形成循环）；原命令能启动、在 5 秒内结束并产生输出时会显示该输出，解除集成时会恢复原配置。

Claude Code [1.0.71](https://code.claude.com/docs/en/changelog#1-0-71) 首次提供自定义状态栏，[2.1.80](https://code.claude.com/docs/en/changelog#2-1-80) 首次提供 `rate_limits`，[2.1.153](https://code.claude.com/docs/en/changelog#2-1-153) 首次提供 `COLUMNS` 和 `LINES`。字段定义以 [Claude Code 状态栏文档](https://code.claude.com/docs/en/statusline)为准。

### Codex CLI

LLM HUD 配置以下原生字段；它们位于 Codex 自身的会话底栏，显示样式和刷新时间由 Codex CLI 决定：

```toml
[tui]
status_line = [
  "model-with-reasoning",
  "current-dir",
  "five-hour-limit",
  "weekly-limit",
  "context-remaining",
]
```

项目级 `.codex/config.toml` 或命令行选择的 profile 可能覆盖用户级配置，`doctor` 只检查用户级基础配置。这里使用的字段需要 Codex CLI [0.99.0](https://github.com/openai/codex/releases/tag/rust-v0.99.0) 或更高版本；当前定义以 [Codex 配置参考](https://learn.chatgpt.com/docs/config-file/config-reference)为准。

Codex 原生状态栏目前没有接入外部渲染器的入口，所以更完整的图形额度条由独立的前台命令提供：

```bash
llm-hud watch codex                    # 每 30 秒原地刷新
llm-hud watch codex --interval 10      # 自定义刷新间隔
llm-hud watch codex --once --no-color  # 输出一次，适合脚本
```

该命令按照 [Codex App Server 文档](https://learn.chatgpt.com/docs/app-server)完成初始化并调用 `account/rateLimits/read`，不直接读取或解析账号凭据。额度条显示已用比例，重置时间使用本地时区；当前实现已用 Codex CLI 0.153.2 验证。Codex 会话的上下文余量仍由原生底栏显示。

### Antigravity CLI (`agy`)

Antigravity CLI 把会话状态 JSON 通过 `stdin` 交给 `llm-hud render agy`。LLM HUD 读取当前模型与推理强度、工作目录、`context_window` 上下文余量，以及 `quota` 中与当前模型匹配的 `5h` 和 `7d`（`weekly`）窗口：使用 Gemini 4 Carbon / Neon / Hydrogen / Argon / Orchestrator 等模型时显示 `gemini-*` 配额桶，切换到 Claude、GPT 或 `o1`/`o3`/`o4` 模型时自动显示 `3p-*` 配额桶（若返回模型专属单窗口配额桶与所属大组共享的另一时间窗口，会自动补齐同大组窗口）；当配额桶已停用、不可用或无法明确判定归属时自动隐藏对应窗口，不跨模型借用数字。

Antigravity CLI 启动时会规范化重写 `settings.json` 并省略等于默认值的字段，LLM HUD 会识别这一规范化形式而不会误报冲突。若安装前已有启用状态的非自身自定义 `statusLine` 命令，LLM HUD 会在 3.5 秒超时预算与单层递归保护下尝试委托执行，并在解除集成时完整还原。完整账户配额明细也可使用 `agy usage` 或会话内的 `/usage` 查看。

### Kiro CLI (`kiro-cli`)

LLM HUD 通过探测 `kiro-cli`（而非 Kiro 桌面 IDE 的 `kiro` 命令）识别 Kiro CLI，并在全局 `~/.kiro/settings/cli.json` 中为 `chat.statusLine.tui` 与 `chat.statusLine.lite` 开启 `usage`（套餐配额已用比例）、`credits`（剩余 Credits）和 `sessionCredits`（本次会话已消耗 Credits）：

```json
{
  "chat.statusLine.tui": {
    "usage": true,
    "credits": true,
    "sessionCredits": true
  },
  "chat.statusLine.lite": {
    "usage": true,
    "credits": true,
    "sessionCredits": true
  }
}
```

用户此前或之后在 `/settings display` 中开启的其他非受管状态栏字段（如 `date`、`time`）会被保留；其中 `usage` 与 `credits` 由 Kiro CLI 在有额度上限的套餐（limited plans）下展示。项目级 `.kiro/settings/cli.json` 可能在对应工作区覆盖全局配置，`doctor` 只检查用户全局配置。

### Kimi CLI

LLM HUD 不接管 Kimi CLI 的工具栏，因为外部状态栏无法获得内置栏展示的全部信息。安装时 Kimi 显示为 `builtin`，解除集成时没有配置需要恢复。

Kimi Code 平台账户可以在 Kimi CLI 中使用 [`/usage`](https://moonshotai.github.io/kimi-cli/en/reference/slash-commands.html#usage) 查看配额；其他 provider 或 API key 不一定提供该命令的数据。

## 常见问题

### 安装后找不到 `llm-hud`

先使用完整路径运行 `~/.local/bin/llm-hud doctor`，再按安装器输出把 `~/.local/bin` 加入 Shell 的 `PATH`。自定义了 `LLM_HUD_BIN_DIR` 时使用对应目录。

### 没有检测到受支持的 CLI

运行时和启动器可能已经安装，但 provider 配置会失败并返回非零状态。安装 Claude Code、Codex CLI、Antigravity CLI（`agy`）、Kiro CLI（`kiro-cli`）或 Kimi CLI 后，运行 `llm-hud install` 重新配置。

### 配置操作报告冲突或错误

停止正在写同一配置文件的其他程序，检查当前配置，再重试。LLM HUD 只有在能够证明改动可以安全合并时才会继续：完整恢复到安装前状态会被识别，Codex 与 Kiro 解除集成时也会保留后来新增的非受管状态栏字段；无法证明安全时会拒绝覆盖。

`llm-hud uninstall --forget` 只删除 LLM HUD 保存的恢复记录，不修改任何 provider 配置。它会放弃以后自动恢复原配置的能力，只应在确认不再需要该记录时使用。

## 高级安装

安装指定 Release：

```bash
curl -fsSL https://github.com/codermali/llm-hud/releases/download/vX.Y.Z/install.sh | sh
```

从本地源码目录安装：

```bash
./install.sh
```

安装器依次尝试 `python3.14` 到 `python3.9`，然后尝试 `python3` 和 `python`。通过远程安装指定解释器：

```bash
curl -fsSL https://github.com/codermali/llm-hud/releases/latest/download/install.sh \
  | LLM_HUD_PYTHON=/path/to/python3.9 sh
```

| 变量 | 用途 | 默认行为 |
| --- | --- | --- |
| `LLM_HUD_PYTHON` | 固定运行 LLM HUD 的 Python | 自动寻找 Python 3.9+ |
| `LLM_HUD_INSTALL_DIR` | 版本化运行时目录 | `$HOME/.local/share/llm-hud` |
| `LLM_HUD_BIN_DIR` | 启动器目录 | `$HOME/.local/bin` |
| `LLM_HUD_STATE_DIR` | provider 恢复状态与观测缓存目录 | 当前用户 home 下的 `.config/llm-hud`；设置 `LLM_HUD_HOME` 后随之改变 |
| `LLM_HUD_HOME` | provider 配置查找、默认状态目录和 HUD 路径缩写使用的 home | 当前用户 home；不改变 Shell 安装器从 `$HOME` 推导的运行时和启动器目录 |
| `LLM_HUD_TARBALL_URL` | 自定义源码包地址 | 与安装脚本同版本的 GitHub Release 包 |
| `LLM_HUD_CHECKSUM_URL` | 自定义 SHA-256 清单 | 默认包使用同一 Release 的清单；自定义 tarball 时必须显式设置，否则跳过校验 |
| `NO_COLOR` | 非空时禁用 `render` 与 `watch` 的 ANSI 颜色输出 | 未设置或为空时按终端/默认策略输出颜色（也可传 `--no-color`） |

自定义 tarball 时应同时提供对应的 checksum URL；否则不会执行 SHA-256 校验。

## 开发与维护

项目遵循语义化版本，1.x 系列保持已有配置、恢复状态和升级路径兼容。开发环境、测试命令和项目结构见 [CONTRIBUTING.md](CONTRIBUTING.md)；版本化运行时、状态 ABI 和发布流程见 [维护者文档](docs/maintainers.md)。问题报告可提交到 [GitHub Issues](https://github.com/codermali/llm-hud/issues)，请附上操作系统、Python 版本、目标 CLI 版本、`llm-hud --version` 和 `llm-hud doctor` 输出。

## 许可证

本项目使用 [MIT License](LICENSE)。为兼容 Python 3.9 和 3.10，源码内置了同为 MIT 许可的 Tomli 2.2.1；其许可证位于 [`src/llm_hud/_vendor/tomli/LICENSE`](src/llm_hud/_vendor/tomli/LICENSE)。
