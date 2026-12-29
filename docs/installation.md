# 高级安装与环境变量

[快速开始](../README.md) · [恢复与排查](recovery.md)

## 使用 2.0.2 发行文件

**升级前**请用 `llm-hud --version` 确认当前版本，再查看对应的升级步骤。可直接从 [2.0.1](#从-201-升级)、[2.0.0](#从-200-升级) 或 [1.3](#从-13-升级) 升级到 2.0.2。脚本和自动化环境要提供可用的绝对主目录。

[GitHub Release](https://github.com/codermali/llm-hud/releases/tag/v2.0.2) 提供六个可执行文件、`install.sh`、`SHA256SUMS` 和 `NOTICE.txt`。安装脚本会选择平台、校验文件并检查版本。只希望配置一个客户端时，以下命令可直接接入 Codex。

```bash
(
  set -eu
  work=$(mktemp -d)
  trap 'rm -f "$work/install.sh"; rmdir "$work"' EXIT
  curl -fsSL https://github.com/codermali/llm-hud/releases/download/v2.0.2/install.sh -o "$work/install.sh"
  sh "$work/install.sh" --provider codex
)
```

把安装命令的 `--provider codex` 换成 `--binary-only` 只安装程序。不带参数会自动配置所有检测到的受管客户端。运行 `llm-hud install --dry-run` 可以只读查看配置计划。

| 系统 | Intel 或 AMD 64 位 | ARM64 |
| --- | --- | --- |
| macOS | [darwin-amd64](https://github.com/codermali/llm-hud/releases/download/v2.0.2/llm-hud-darwin-amd64) | [darwin-arm64](https://github.com/codermali/llm-hud/releases/download/v2.0.2/llm-hud-darwin-arm64) |
| Linux、WSL | [linux-amd64](https://github.com/codermali/llm-hud/releases/download/v2.0.2/llm-hud-linux-amd64) | [linux-arm64](https://github.com/codermali/llm-hud/releases/download/v2.0.2/llm-hud-linux-arm64) |
| Windows | [windows-amd64.exe](https://github.com/codermali/llm-hud/releases/download/v2.0.2/llm-hud-windows-amd64.exe) | [windows-arm64.exe](https://github.com/codermali/llm-hud/releases/download/v2.0.2/llm-hud-windows-arm64.exe) |

### macOS 和 Linux 手工安装

例如在 Apple 芯片 Mac 的下载目录中，下载上表对应的程序和[校验清单](https://github.com/codermali/llm-hud/releases/download/v2.0.2/SHA256SUMS)，仅校验本次下载的文件。Linux 可将 `shasum -a 256` 替换为 `sha256sum`。

```bash
file=llm-hud-darwin-arm64
awk -v name="$file" '$2 == name' SHA256SUMS | shasum -a 256 -c - &&
  chmod +x "$file" &&
  "./$file" self-install
```

### Windows PowerShell

下载对应架构的程序和同一版本的 [SHA256SUMS](https://github.com/codermali/llm-hud/releases/download/v2.0.2/SHA256SUMS)，在两者所在的目录中执行。ARM64 设备需替换第一行的文件名。Go 版可直接在 PowerShell 中安装和使用。

```powershell
$file = "llm-hud-windows-amd64.exe"
$expected = (Get-Content .\SHA256SUMS | Where-Object { $_.EndsWith("  $file") }) -split '\s+'
if ((Get-FileHash -Algorithm SHA256 ".\$file").Hash -ne $expected[0]) { throw "SHA256 mismatch" }
& ".\$file" self-install
if ($LASTEXITCODE -ne 0) { throw "Installation failed" }
& "$HOME\.local\bin\llm-hud.exe" --version
& "$HOME\.local\bin\llm-hud.exe" install --dry-run
```

### 选择版本

发行脚本内嵌版本标签。它从该标签下载可执行文件和清单，核对摘要与版本后安装。建议自动化脚本固定标签。`releases/latest/download/install.sh` 始终跟随 GitHub 标记的最新正式版。旧版脚本可能忽略新参数。

请先确认下载成功再运行安装器。若把下载直接通过管道交给 Shell，某些环境会把下载失败当成安装成功。

## 从 2.0.1 升级

2.0.2 沿用 2.0.1 的配置、显示偏好和恢复格式。

1. 保留客户端配置、`~/.config/llm-hud` 和原有目录覆盖变量。Windows 请先关闭正在调用旧程序的客户端。
2. 按[首页操作](../README.md#先预览再接入)使用 `--binary-only`，或对已校验的 2.0.2 程序执行 `self-install`。这一步部署程序并备份被替换的旧文件，不接管新客户端。
3. 查看安装位置的程序版本。默认路径运行 `"$HOME/.local/bin/llm-hud" --version`，Windows PowerShell 运行 `& "$HOME\.local\bin\llm-hud.exe" --version`，应输出 `llm-hud 2.0.2`。若直接执行 `llm-hud --version` 的结果不同，请先[排查旧入口](recovery.md#备份缺失或升级后仍是旧版)。使用 `llm-hud doctor --provider codex` 检查目标，按需替换客户端名。路径未变时无需重复启用 Codex 底栏。重开客户端以加载新版。
4. 如需回退，请先保存当前配置与记录，关闭客户端，再将安装时打印的旧文件备份恢复到原程序路径。若当前存在未完成的事务，请优先用相同版本和路径处理。

## 从 2.0.0 升级

可以直接[按上述步骤升级到 2.0.2](#从-201-升级)。若需修复 2.0.0 写出的 Kiro 记录，先用 `llm-hud install --provider kiro --dry-run` 核对，再按[恢复指南](recovery.md#kiro-回退)重装该项。只更新程序不会主动重写记录。

## 从 1.3 升级

1. 先保留原有配置、`~/.config/llm-hud` 和旧运行时，继续使用原来的安装和配置路径。在 Windows 上如用过托管的 Codex MCP 底栏，先用旧版执行 `llm-hud codex-footer restore`，再关闭客户端。手工注册的服务需要自行核对命令路径。
2. 安装新程序。可以按[首页步骤](../README.md#先预览再接入)使用 `--binary-only`，或运行校验后的程序并传入 `self-install`。替换已有托管文件前会保存备份。2.0.2 会检查 1.x 启动器的归属记录和完整命令。若曾添加解释器参数或换过脚本，先阅读[如何保留自定义启动器](recovery.md#升级时拒绝覆盖启动器)。Windows 的新文件名为 `llm-hud.exe`，原有的同名无扩展名脚本可能仍在，请用明确的 `.exe` 路径检查版本。
3. 用新程序执行 `llm-hud --version` 和 `llm-hud install --dry-run`。对需要更新路径的客户端分别执行 `llm-hud install --provider <名称>`，避免接入其他工具。旧版 Python 直接启动命令、从仓库配置的命令和 Windows 的脚本路径都应重点核对。
4. 用 `llm-hud doctor --provider <名称>` 检查结果。需要图形底栏时运行 `llm-hud codex-footer enable`，重新启动 Codex 并通过 `/statusline` 核实。
5. 若 Kiro 在初装时没有对应的界面设置，之后添加过 `time` 等个人开关并用 2.0.0 重装，旧版可能拒绝读取记录。请先参考[Kiro 回退说明](recovery.md#kiro-回退)。
6. 需要回退时先关闭客户端，保留当前程序和恢复记录。确认原运行时和解释器可用后，按安装时打印的路径还原备份到原位置。Windows 若保留了 1.x 脚本可改回原入口。对曾更新过路径的客户端重新核对设置。

## 环境变量

| 变量 | 用途 | 默认行为 |
| --- | --- | --- |
| `LLM_HUD_INSTALL_DIR` | 升级锁与旧程序备份的父目录 | `$HOME/.local/share/llm-hud` |
| `LLM_HUD_BIN_DIR` | 启动器目录 | `$HOME/.local/bin` |
| `LLM_HUD_STATE_DIR` | 恢复记录、观测缓存及默认外观文件所在目录 | 默认使用 `~/.config/llm-hud`。未指定此变量时跟随 `LLM_HUD_HOME` |
| `LLM_HUD_CONFIG` | [显示偏好](appearance.md)文件（1.3.0 起） | 默认读取状态目录下的 `config.json`。默认文件可缺省，显式指定的文件必须可读 |
| `LLM_HUD_HOME` | provider 配置查找、默认状态目录和 HUD 路径缩写使用的 home | 当前用户 home。不改变 Shell 安装器从 `$HOME` 推导的运行时和启动器目录 |
| `LLM_HUD_RELEASE_BASE` | 发行脚本的资源目录，支持 HTTPS 或本地 file URL | 对应标签的 GitHub Release |
| `LLM_HUD_LOCAL_BINARY` | 从本地可信文件部署，用于隔离测试 | 不设置时使用源码构建或发行下载 |
| `NO_COLOR` | 非空时禁用 LLM HUD 终端颜色和 MCP 底栏自定义颜色 | `render`、`watch` 和 `preview` 也可传 `--no-color`。`watch` 输出到管道时自动关闭颜色 |

2.x 主程序不使用 `LLM_HUD_PYTHON`、`LLM_HUD_TARBALL_URL`、`LLM_HUD_CHECKSUM_URL`。如有 1.x 自动化脚本，请检查这些覆盖项和旧的 `llm-hud.tar.gz` 下载地址。2.x 的安装器按系统和架构下载单个程序。

用于隔离测试的 `LLM_HUD_<PROVIDER>_BIN` 可指定客户端命令，设为空字符串表示不探测该客户端。`LLM_HUD_COMMAND_PATH` 可为直接执行的 `llm-hud install` 指定绝对程序路径。安装脚本在正式配置前会清除这一项，确保配置指向已安装的程序。

### 主目录和工作目录

安装程序和接入客户端使用两组路径。尽量在同一用户和相同环境下安装、检查及撤回。

- **部署程序**时，`install.sh` 从 `HOME` 推导安装目录，`self-install` 使用系统用户主目录。Windows 原生程序使用 `USERPROFILE`。若无法推导，请同时指定绝对的 `LLM_HUD_BIN_DIR` 和 `LLM_HUD_INSTALL_DIR`。
- **配置客户端**时，使用绝对的 `HOME` 或 `LLM_HUD_HOME`。若不依赖主目录，需显式指定绝对的 `LLM_HUD_STATE_DIR` 和所选客户端配置路径。`LLM_HUD_HOME` 不会改变程序的部署位置。
- **查看外观**时，`preview --config` 支持相对路径。环境变量 `LLM_HUD_CONFIG`、`LLM_HUD_STATE_DIR` 和上表的程序目录应使用绝对路径。

2.0.0 直接运行 CLI 时，如果缺少主目录，可能误写当前工作目录。从 2.0.1 起，在无法推导绝对路径时会拒绝修改，基础渲染仍可工作。

## 客户端配置路径

下表按从左到右的顺序选择路径。对文件级覆盖、`CLAUDE_CONFIG_DIR` 和 `CODEX_HOME`，非空但无法解析为绝对路径的值会导致操作失败，避免写入错误位置。文件级覆盖仅改变 LLM HUD 读写的位置，客户端本身也要使用同一个文件。安装、诊断和恢复时请保持路径一致。

| 客户端 | LLM HUD 文件级覆盖 | 客户端目录覆盖 | 默认路径 |
| --- | --- | --- | --- |
| Claude Code | `LLM_HUD_CLAUDE_SETTINGS` | `$CLAUDE_CONFIG_DIR/settings.json` | `~/.claude/settings.json` |
| Codex CLI | `LLM_HUD_CODEX_CONFIG` | `$CODEX_HOME/config.toml` | `~/.codex/config.toml` |
| Antigravity CLI | `LLM_HUD_AGY_SETTINGS` | 无 | `~/.gemini/antigravity-cli/settings.json` |
| Kiro CLI | `LLM_HUD_KIRO_CONFIG` | `$KIRO_HOME/settings/cli.json` | `~/.kiro/settings/cli.json` |

默认路径中的 `~` 可由 `LLM_HUD_HOME` 替换。Kiro 只接受有效的绝对目录，忽略文件系统根目录、用户主目录及其上级目录。Kimi 保留内置工具栏，LLM HUD 不写其配置文件。

## 安装边界

部署新程序与写入各客户端设置分开处理。已安装程序在版本自检失败时尝试还原之前的可执行文件。某个客户端配置失败时，返回非零退出码，程序和已成功的配置会保留。需要重试时使用 `llm-hud install --provider <名称>`。关闭仍在使用旧程序的 Windows 客户端后再升级。

安装或恢复时请避免同时编辑配置。程序会在写入前再次比较配置目标、内容和权限，发现外部修改时拒绝覆盖。并发边界见[维护者文档](maintainers.md#provider-配置安全)。

## 从源码验证当前分支

需要 Go 1.25+。仓库的 `./bin/llm-hud` 会按需构建 `build/llm-hud`。配置指向实际二进制文件，清理构建目录前应先撤销这些设置。可以先运行以下只读命令检查版本和探测结果。

```bash
./bin/llm-hud --version
./bin/llm-hud providers
```

只有希望将当前源码安装到自己的环境时才执行 `./install.sh`。它会配置所有检测到的受管客户端，保留 Kimi 内置工具栏。贡献者可以先用[隔离检查](../CONTRIBUTING.md)验证改动。

## 预览客户端配置

从 1.3.0 起，运行以下命令可在配置客户端之前检查将要修改的字段。尚未安装时，可在仓库根目录用 `./bin/llm-hud` 代替 `llm-hud`。

```bash
llm-hud install --dry-run
llm-hud install --provider claude --dry-run
```

默认检查检测到的客户端。显式指定 `claude`、`codex`、`agy` 或 `kiro` 时，即使尚未安装该 CLI，也能查看预配置计划。Kimi 没有需要预配置的字段，指定 `--provider kimi` 时需能找到 `kimi` 命令。

预览会列出目标路径、受管字段、恢复记录的处理方式和可能的冲突。源码启动器与已安装启动器的路径不同，预览可能提示更新命令。请使用准备执行正式配置的同一个启动器预览。

- `[planned]` 表示将新增或调整受管值或恢复记录。
- `[unchanged]` 表示这些值已匹配。若配置和记录都无需更改，重新安装将跳过写入。
- `[builtin]` 表示保留 Kimi 内置工具栏。
- `[conflict]` 或 `[error]` 会返回非零。遇到中断事务时保留原始记录，按[恢复指南](recovery.md)处理。

预览不会获取写锁、创建状态目录、运行旧命令或恢复事务。它反映读取时的状态，无法保证随后有写权限或文件未被并发修改。正式安装会重新检查。

**不要用 `./install.sh --dry-run` 做预览。** 2.x 安装脚本会拒绝这个参数。1.3.0 脚本会忽略它并继续安装。
