# Contributing to LLM HUD

感谢你帮助改进 LLM HUD。提交改动时，请优先保持已有配置、状态文件和升级路径的跨版本兼容性。

## 开发环境

2.x 使用 Go 1.25+，主程序无 Python 和 CGO 依赖。仓库保留 Python 1.3.0 作为对照实现，Python 脚本用于发行回归、客户端检查和基准测量。请在仓库根目录执行以下命令。

```bash
go mod verify
go test ./...
go vet ./...
go build -trimpath -o build/llm-hud ./cmd/llm-hud
./build/llm-hud preview --columns 88 --no-color
```

Windows 请给输出路径加 `.exe`。如果终端里的 `llm-hud` 来自以前的安装，请用 `./build/llm-hud --version` 核对本次构建。在 macOS 或 Linux 上可用 `make check` 构建并验证旧版升级（需 Python 3.9+），另用 `go test -race ./...` 检查竞态。`./bin/llm-hud` 是源码入口，按需编译到 `build/`。正式安装只用编译出的文件。

涉及客户端设置和安装的测试必须使用临时 HOME 和临时配置。测试可以通过 `LLM_HUD_HOME`、`LLM_HUD_STATE_DIR`、`LLM_HUD_CLAUDE_SETTINGS`、`LLM_HUD_CODEX_CONFIG`、`LLM_HUD_AGY_SETTINGS`、`LLM_HUD_KIRO_CONFIG`、`LLM_HUD_<PROVIDER>_BIN` 和 `LLM_HUD_COMMAND_PATH` 隔离。不要在真实用户配置上执行安装测试。

## 项目结构

```text
cmd/llm-hud/             命令行、安装、诊断、MCP、前台面板和子进程
cmd/llm-hud/VERSION      2.x 版本来源，编译时嵌入
internal/hud/            输入解析、样式、终端渲染和 Codex 界面
internal/integration/    客户端发现、配置变更、恢复记录和事务
internal/store/          文件快照、跨平台锁和原子替换
internal/values/         严格 JSON 解码与数值转换
install.sh               从检出版本或对应 Release 部署
scripts/build_release.sh 交叉构建、许可证和校验清单
scripts/smoke_release.sh 隔离安装发行资产并恢复
scripts/test_upgrade.py  1.3.0 和 2.x 双向恢复检查
scripts/                 客户端检查、兼容性报告和基准
legacy/v1/               1.3.0 Python 实现，作为回归和升级基线
tests/                   1.x 回归测试和兼容性报告测试
```

## 修改原则

- 一个提交只处理一个逻辑问题，并让实现、回归测试和必要文档一起落地。
- 不要把 `legacy/v1/scripts/runtime_control.py` 或 `legacy/v1/scripts/llm-hud-dispatcher` 简单改为从当前 `llm_hud` 包导入实现。它们必须在分发前独立验证 active runtime，不能依赖尚未验证的包代码。
- 修改 runtime marker、activation、stable control、launcher state 或 provider state 前，先阅读 `tests/test_stable_control.py`、`tests/test_runtime.py` 和 `tests/test_state_abi.py` 中钉住的协议。
- provider 配置必须保守修改、保存恢复状态，并在检测到可观察的外部编辑时拒绝静默覆盖。
- 提交署名归维护者，不附加 AI 工具的署名行；仓库中的 `.claude/settings.json` 为使用 Claude Code 的贡献者固定了这一行为。
- Windows 支持是正式功能。涉及路径、换行、权限、原子替换、文件锁或安装事务的改动必须考虑原生 Windows 行为，并补充相应测试。

## 测试范围

只改根目录的 `README.md`、`CONTRIBUTING.md` 或 `docs/` 下的 Markdown 时，可以在 POSIX 环境中复现 [GitHub Actions 文档检查](docs/maintainers.md#仓库与持续集成)。检查使用 Python 3.9+，不需要构建程序或访问网络。

```bash
python3 -B -m unittest -v tests.test_documentation scripts.test_upgrade.Upgrade.test_download_examples_fail_closed
```

完整测试与发行包验证命令如下。

```bash
go test ./internal/hud ./internal/integration
go test ./cmd/llm-hud ./internal/store ./internal/values
go test ./...
python3 -B scripts/test_upgrade.py -v
python3 -B -m unittest discover -s tests -t . -q
sh -n install.sh
sh scripts/build_release.sh
sh scripts/smoke_release.sh "build/release/v$(cat cmd/llm-hud/VERSION)"
```

旧版兼容检查使用 Python 3.9 或更高版本。`scripts/test_upgrade.py` 要求先构建 2.x 二进制文件。脚本在 POSIX 上用替身命令验证历史记录读写、Kiro 重装后回退、用户改过的 1.x 启动器、程序权限、安装参数、文档中的下载失败处理和卸载。用已发布的 2.x 文件做升级检查是额外的发行验证。Go 单测直接覆盖 2.x，Python 的旧版单测数量不代表新版的覆盖率。验证旧版代码和辅助脚本可运行 `ruff check --config legacy/v1/pyproject.toml legacy/v1/src tests scripts`。

对比不同版本时，请用[跨包覆盖率统计命令](docs/verification.md#复测方法)生成可比较的报告。2.0.2 的[覆盖率和验证范围](docs/verification.md#如何理解覆盖率)包含分包结果、分母和未覆盖语句数。

`python3 scripts/bench_render.py /path/to/llm-hud --provider all --runs 30` 分别检查 Claude 和 Antigravity 的真实启动器输出，报告预热后中位数和 P95。脚本使用独立状态目录并清除外观文件覆盖，避免本机偏好或已有委托命令影响测量。可用 `--max-p95-ms` 指定同环境下的回归阈值。结果受可执行文件版本、硬件、文件系统和缓存影响，记录这些条件后再比较；不要从总耗时反推出启动、解析或渲染中某一步的耗时。

## 检查上游客户端

检查脚本调用 `build/llm-hud`（Windows 上为 `build/llm-hud.exe`）。先从同一份源码重新构建并核对版本。报告的 LLM HUD 版本取自 `cmd/llm-hud/VERSION`，不能单独证明正在运行的二进制就是本次构建。

```bash
make build
go test ./...
python3 scripts/check_clients.py
python3 scripts/check_clients.py --require-all
```

脚本从 PATH 查找客户端，在临时 HOME 内创建配置，检查安装预览没有写入客户端设置或状态目录，再运行离线预览、安装、诊断、重装与恢复。它检查 Codex 的严格配置和 App Server schema、Kiro 的设置读回、Claude 和 Antigravity 的样本渲染以及 Kimi 的文件保留。缺少单个客户端默认跳过，`--require-all` 要求五个全部存在。脚本不会发起模型对话，也不证明登录套餐或交互界面显示正常。

版本更新时在独立的测试工作区检查 Claude 的 88 列边界、Antigravity 的模型切换、Kiro 两套界面和 Codex 的原生与 MCP 切换。记录客户端实际版本、操作系统和未测项。只将合成或已脱敏的样本加入测试，不提交原始会话或账号输出。

### 不登录也能验证的真实终端

使用 Python 3.11+ 在单独的测试环境运行。下列依赖只供终端测试使用，不随 LLM HUD 发布。每个命令只要求对应的客户端可从 PATH 找到。

```bash
python -m pip install pyte==0.8.2 pexpect==4.9.0
python scripts/check_terminal.py claude
python scripts/check_terminal.py claude --initialized-claude
python scripts/check_terminal.py kimi
python scripts/check_terminal.py codex
```

`--initialized-claude` 在临时目录模拟已完成首次引导的配置，单独标记报告，仍执行工作区和本机测试密钥确认。请与全新引导的结果分开记录。

Claude 和 Kimi 用公开 CLI 进入临时空工作区，使用独立 HOME 和虚构的本地测试密钥。对话请求发往 `127.0.0.1` 的临时端口。脚本仅在确认工作区为空后处理首次信任提示，不会信任源码仓库。Claude 检查两轮流式响应之间的上下文余量变化和会话内切换显示密度，Kimi 检查内置工具栏、`/status` 和 `/usage`，并核对安装及卸载没有改写其工具栏。限额、重置时间、缺失字段与超额等场景由离线样本补充覆盖。没有订阅账号也应继续执行这两层检查。

Windows 的 Codex 检查使用原生 Python 3.13、Git Bash 和 `codex.exe`。用 `python -m pip install pyte==0.8.2 pywinpty==3.1.2` 准备依赖，再执行 `python scripts/check_terminal.py codex`。脚本用 Git Bash 部署 Windows 可执行文件，检查直接调用 `llm-hud.exe` 的 MCP 命令，实际进入 Codex 主界面并确认自定义标题顺序，切回原生字段后重新启动，再恢复配置并卸载。模型提供方指向本机回环地址，不发起模型对话。

[Client compatibility](https://github.com/codermali/llm-hud/actions/workflows/clients.yml) 可手动选择 `installed`、`windows`、`terminal` 或 `all`。客户端界面文字、平台包布局或首次启动提示变化时，应先确认具体变化，再调整检查。

### 兼容性报告

```bash
report_dir="$(mktemp -d)"
python3 scripts/check_clients.py --require-all --report "$report_dir/installed.json"
python3 scripts/check_terminal.py claude --report "$report_dir/claude.json"
```

终端示例使用前一节的测试环境。两个脚本接受可选的 `--report 文件路径`，请先创建父目录。已有的同名报告会被覆盖。报告包含 UTC 检查时间、系统和架构、Python 与 LLM HUD 版本、检查类型、整体结论与分客户端结果。工作流还会记录 Git 提交。客户端版本只保留三段数字，无法提取时为 `null`。不会写入账号、配置、对话、终端日志或异常原文。

报告使用独立的 schema 1。`suite` 为 `installed` 或 `terminal`，`healthy` 为整体结论。按客户端名读取 `clients` 中的 `version`、`status` 和 `checks`。结果为 `ok`、`skip` 或 `fail`，中断后未完成的客户端保留 `not_run`。缺少单个客户端时，默认记录 `skip`，指定 `--require-all` 时记录 `fail`。未检测到任何客户端时，脚本返回非零。安装检查复用 `doctor --live --json`，另做只读预览、配置读回、重装和恢复检查。终端检查只覆盖本次选择的客户端。即使可选检查被跳过，整体仍可能通过。

每周和手动执行的客户端工作流在各作业摘要中列出结果，并将每组报告分别上传为 `compatibility-*` 工件，保留 30 天。脚本失败时仍尝试保存部分结果。安装依赖阶段失败或进程被强制中止时可能没有报告。

## 提交问题

Bug 报告请附上：

- 操作系统及版本；
- LLM HUD 和目标 CLI 版本，源码构建时附 Go 版本；
- `llm-hud doctor --json` 输出，旧版本请附脱敏后的 `llm-hud doctor` 输出；
- 最小复现步骤；
- 是否使用自定义安装目录或 provider 配置目录。

不要提交 API key、访问令牌、完整私有配置或其他敏感数据。

维护者发布步骤和协议约束见 [`docs/maintainers.md`](docs/maintainers.md)。
