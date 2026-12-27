# Contributing to LLM HUD

感谢你帮助改进 LLM HUD。提交改动时，请优先保持已有配置、状态文件和升级路径的跨版本兼容性。

## 开发环境

需要 Python 3.9 或更高版本。项目运行时只依赖 Python 标准库和源码内置的 Tomli，不要求创建虚拟环境；开发者可以按自己的习惯使用虚拟环境。

完整检查命令：

```bash
python3.9 -m unittest discover -s tests -t . -v
python3.9 -m pip install 'ruff==0.16.*'
python3.9 -m ruff check --no-cache src tests scripts
sh -n install.sh
python3.9 bin/llm-hud providers
```

涉及用户配置和安装状态的测试使用临时路径（通过 `LLM_HUD_HOME`、`LLM_HUD_STATE_DIR`、`LLM_HUD_CLAUDE_SETTINGS`、`LLM_HUD_CODEX_CONFIG`、`LLM_HUD_AGY_SETTINGS`、`LLM_HUD_KIRO_CONFIG`、`LLM_HUD_<PROVIDER>_BIN` 与 `LLM_HUD_COMMAND_PATH` 隔离），不应修改本机真实的 Claude Code、Codex CLI、Antigravity CLI、Kiro CLI 或 Kimi CLI 配置。

GitHub Actions 在 Linux 上覆盖 Python 3.9、3.11 和 3.14 单元测试、Python 3.8 拒绝运行守卫、wheel/sdist 发行包校验及 `curl | sh` 引导烟测；在 macOS 上用 Python 3.14 运行完整测试并在 `macos-15` 上用 Apple Command Line Tools 的 Python 3.9 做安装烟测；在原生 Windows 上覆盖 Python 3.9/3.13 的可移植核心模块与 CLI 管道编码测试、安装失败恢复，以及通过 Git Bash 完成安装、升级、`doctor` 和解除集成。

## 项目结构

```text
install.sh                       Release 和本地源码安装入口
bin/llm-hud                      源码树命令入口
scripts/llm-hud-dispatcher       安装后固定的稳定分发器
scripts/runtime_control.py       独立于当前运行时的启动控制
scripts/bench_render.py          状态栏端到端基准
scripts/check_clients.py         临时目录中的真实客户端检查
scripts/check_terminal.py        交互界面检查与配置还原
scripts/client_report.py         兼容性 JSON 报告和工作流摘要
scripts/terminal_gateway.py      仅监听本机的 Messages 测试服务
scripts/verify_distribution.py   wheel/sdist 内容检查
.github/workflows/               跨平台测试和 Release 工作流
src/llm_hud/
├── _platform.py                 Windows/POSIX 文件锁和权限差异
├── _tomllib.py                  标准库与内置 Tomli 的兼容入口
├── _vendor/tomli/               Python 3.9/3.10 使用的 TOML 解析器
├── _version.py                  唯一版本号来源
├── cli.py                       命令行入口与渲染快速路径
├── diagnostics.py               显式启用的本机检查和额度诊断
├── codex_app_server.py          Codex App Server 进程与 stdio 请求
├── codex_watch.py               前台额度面板
├── codex_mcp.py                 可选的 Codex MCP 状态栏服务
├── hud.py                       共享 HUD 数据模型和渲染器
├── installer.py                 安装主流程、稳定控制层与失败恢复
├── install_files.py             文件身份快照、原子替换和回滚
├── launcher.py                  外部启动器与指针
├── runtime_cleanup.py           运行时修复隔离和旧版本清理
├── runtime.py                   版本化运行时与激活记录
├── paths.py                     配置和状态路径
├── preferences.py               显示偏好校验与按客户端覆盖
├── preview.py                   使用本地样本的离线预览
├── storage.py                   文件、锁、快照和 JSON 操作
├── toml_edit.py                 保守修改 Codex TOML 配置
└── providers/
    ├── __init__.py              能力声明与延迟加载
    ├── agy.py                   Antigravity CLI 集成
    ├── agy_command.py           Antigravity 启动命令与平台差异
    ├── payload.py               数值、路径、上下文与 JSON 解码
    ├── *_payload.py             各客户端输入与快照转换
    ├── observations.py          Claude 有界观测缓存
    ├── delegation.py            委托旧命令、递归保护与超时清理
    ├── base.py                  provider 接口与共享事务协议
    ├── claude.py                Claude Code 集成
    ├── codex.py                 Codex CLI 原生状态栏集成
    ├── codex_footer.py          选择底栏、注册和恢复
    ├── kimi.py                  Kimi CLI 内置工具栏声明
    └── kiro.py                  Kiro CLI 原生状态栏集成
tests/                           单元、安装事务和跨版本协议测试
```

## 修改原则

- 一个提交只处理一个逻辑问题，并让实现、回归测试和必要文档一起落地。
- 不要把 `scripts/runtime_control.py` 或 `scripts/llm-hud-dispatcher` 简单改为从当前 `llm_hud` 包导入实现。它们必须在分发前独立验证 active runtime，不能依赖尚未验证的包代码。
- 修改 runtime marker、activation、stable control、launcher state 或 provider state 前，先阅读 `tests/test_stable_control.py`、`tests/test_runtime.py` 和 `tests/test_state_abi.py` 中钉住的协议。
- provider 配置必须保守修改、保存恢复状态，并在检测到可观察的外部编辑时拒绝静默覆盖。
- 提交署名归维护者，不附加 AI 工具的署名行；仓库中的 `.claude/settings.json` 为使用 Claude Code 的贡献者固定了这一行为。
- Windows 支持是正式功能。涉及路径、换行、权限、原子替换、文件锁或安装事务的改动必须考虑原生 Windows 行为，并补充相应测试。

## 测试范围

根据改动选择定向测试，再运行完整测试。例如：

```bash
python3.9 -m unittest -v tests.test_claude tests.test_agy tests.test_kiro tests.test_hud
python3.9 -m unittest -v tests.test_runtime tests.test_stable_control
python3.9 -m unittest -v tests.test_installer tests.test_installer_module
python3.9 -m unittest discover -s tests -t . -v
```

涉及安装器时还应运行 `sh -n install.sh`；涉及发布内容时运行：

```bash
python3.9 -m pip install 'build==1.3.*'
python3.9 -m build
python3.9 scripts/verify_distribution.py dist
```

`python3 scripts/bench_render.py /path/to/llm-hud --provider all --runs 30` 分别检查 Claude 和 Antigravity 的真实启动器输出，报告预热后中位数和 P95。脚本使用独立状态目录，避免触发本机已有委托命令。可用 `--max-p95-ms` 指定同环境下的回归阈值。结果受固定解释器、硬件、文件系统和缓存影响，记录这些条件后再比较；不要从总耗时反推出解释器启动、导入、稳定控制校验或渲染中某一步的耗时。

## 检查上游客户端

```bash
python3 -m unittest -v tests.test_compatibility tests.test_codex_mcp tests.test_codex_footer tests.test_diagnostics
python3 scripts/check_clients.py
python3 scripts/check_clients.py --require-all
```

脚本从 PATH 查找客户端，在临时 HOME 内创建配置，运行源码版的安装、诊断、重装与恢复。它检查 Codex 的严格配置和 App Server schema、Kiro 的设置读回、Claude 和 Antigravity 的样本渲染以及 Kimi 的文件保留。缺少单个客户端默认跳过，`--require-all` 要求五个全部存在。脚本不会发起模型对话，也不证明登录套餐或交互界面显示正常。

版本更新时在独立的测试工作区检查 Claude 的 88 列边界、Antigravity 的模型切换、Kiro 两套界面和 Codex 的原生与 MCP 切换。记录客户端实际版本、操作系统和未测项。只将合成或已脱敏的样本加入测试，不提交原始会话或账号输出。

### 不登录也能验证的真实终端

使用 Python 3.11+ 在单独的测试环境运行。下列依赖只供终端测试使用，不随 LLM HUD 发布。每个命令只要求对应的客户端可从 PATH 找到。

```bash
python -m pip install pyte==0.8.2 pexpect==4.9.0
python scripts/check_terminal.py claude
python scripts/check_terminal.py kimi
python scripts/check_terminal.py codex
```

Claude 和 Kimi 用公开 CLI 进入临时空工作区，使用独立 HOME 和虚构的本地测试密钥。对话请求发往 `127.0.0.1` 的临时端口。脚本仅在确认工作区为空后处理首次信任提示，不会信任源码仓库。Claude 检查两轮流式响应之间的上下文余量变化和会话内切换显示密度，Kimi 检查内置工具栏、`/status` 和 `/usage`，并核对安装及卸载没有改写其工具栏。限额、重置时间、缺失字段与超额等场景由离线样本补充覆盖。没有订阅账号也应继续执行这两层检查。

Windows 的 Codex 检查使用原生 Python 3.13、Git Bash 和 `codex.exe`。用 `python -m pip install pyte==0.8.2 pywinpty==3.1.2` 准备依赖，再执行 `python scripts/check_terminal.py codex`。脚本用 Git Bash 做托管安装，检查 MCP 命令，实际进入 Codex 主界面并确认自定义标题顺序，切回原生字段后重新启动，再恢复配置并卸载。模型提供方指向本机回环地址，不发起模型对话。

[Client compatibility](https://github.com/codermali/llm-hud/actions/workflows/clients.yml) 可手动选择 `installed`、`windows`、`terminal` 或 `all`。客户端界面文字、平台包布局或首次启动提示变化时，应先确认具体变化，再调整检查。

### 兼容性报告

```bash
python3 scripts/check_clients.py --require-all --report installed.json
python3 scripts/check_terminal.py claude --report claude.json
```

两个脚本接受可选的 `--report 文件路径`，每次写入一份 JSON，请为各次运行选择独立的文件名。报告包含 UTC 检查时间、系统和架构、Python 与 LLM HUD 版本、检查类型、整体结论与分客户端结果。工作流还会记录 Git 提交。客户端版本只保留三段数字，无法提取时为 `null`。不会写入账号、配置、对话、终端日志或异常原文。

读取 `clients` 中各项的 `status` 和 `checks`。结果为 `ok`、`skip` 或 `fail`，中断后未完成的客户端保留 `not_run`。安装检查复用 `doctor --live --json`，另做只读预览、配置读回、重装和恢复检查。终端检查只覆盖本次选择的客户端。即使可选检查被跳过，整体仍可能通过。

每周和手动执行的客户端工作流在各作业摘要中列出结果，并将每组报告分别上传为 `compatibility-*` 工件，保留 30 天。脚本失败时仍尝试保存部分结果。安装依赖阶段失败或进程被强制中止时可能没有报告。

## 提交问题

Bug 报告请附上：

- 操作系统及版本；
- Python、LLM HUD 和目标 CLI 版本；
- `llm-hud doctor --json` 输出，旧版本请附脱敏后的 `llm-hud doctor` 输出；
- 最小复现步骤；
- 是否使用自定义安装目录、provider 配置目录或 Python。

不要提交 API key、访问令牌、完整私有配置或其他敏感数据。

维护者发布步骤和协议约束见 [`docs/maintainers.md`](docs/maintainers.md)。
