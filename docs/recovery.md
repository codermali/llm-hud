# 排查、恢复与卸载

先运行 `llm-hud doctor` 查看本机诊断。若找不到命令，默认托管安装可用 `~/.local/bin/llm-hud doctor`。1.3.0 起，提交问题时可附 [`llm-hud doctor --json`](compatibility.md#机器可读诊断) 的结果。分享文本输出前请隐去用户名、项目路径等私有信息。

## 已配置，为什么底栏没有变化

| 症状 | 先检查 |
| --- | --- |
| Claude 或 Antigravity 没有 HUD | 重新打开客户端，核对用户配置目录、启动器是否存在，以及工作区是否可信。Claude 在未信任目录中不会运行命令。Antigravity 连续失败时可在排除问题后使用 `/statusline enable` |
| 修改外观没有生效，或目录重新出现 | 用 `llm-hud preview` 校验当前文件。检查 `LLM_HUD_CONFIG` 和 `LLM_HUD_STATE_DIR` 是否也传给实际渲染进程。无效配置会回退到默认样式。Codex 原生底栏、Kiro 和 Kimi 的布局由客户端控制 |
| Codex 仍显示另一个底栏 | 对照 `llm-hud codex-footer status` 和会话内的 `/statusline`，检查 profile 和项目配置。用 LLM HUD 管理过的底栏可通过 `llm-hud codex-footer native` 切回原生，重启 Codex 后生效 |
| Codex 显示 MCP 初始化失败 | 用 `codex mcp list` 核对名称、路径和参数。若由 LLM HUD 管理，先按下文恢复选择。仅对自己手动注册的服务执行[手动移除步骤](compatibility.md#可选的会话内图形底栏) |
| 只有周额度或没有条形图 | 先核实客户端是否提供相应窗口。Codex 可运行 `llm-hud watch codex --once --no-color`，Claude 使用 `/usage`，Antigravity 使用 `agy usage`。新会话首次收到响应前可能没有统计值 |
| Kiro 没有 Credits | 检查套餐是否显示该项，以及工作区设置。运行 `kiro-cli settings chat.statusLine.tui --format json`，精简界面将 `tui` 换为 `lite` |
| Kimi 显示 `builtin` | 这是预期结果。LLM HUD 保留 Kimi 内置工具栏，可用 `llm-hud doctor --provider kimi --live` 检查 |
| Kimi 的 `/usage` 只有会话用量和上下文 | 使用 API Key 且没有订阅套餐时，套餐额度不适用。无需重装，详见 [Kimi 用量说明](compatibility.md#kimi-code-cli) |
| 安装器报告部分失败 | 程序和已成功配置的客户端会保留。按具体错误排查后，用 `llm-hud install --provider <名称>` 只重试失败项 |

客户端的最低版本、账号条件和验证范围见[兼容性说明](compatibility.md)。

## 备份缺失或升级后仍是旧版

- **恢复记录缺失**时，先核对 `LLM_HUD_STATE_DIR`、`LLM_HUD_HOME` 和[各客户端路径](installation.md#客户端配置路径)。请优先找回原记录。重新接入 Codex 只能备份当前字段，无法推断首次安装前的排列。不要直接删除所有看起来像 HUD 的字段。
- **仍显示 1.x** 时，先直接运行 `"$HOME/.local/bin/llm-hud" --version`。Windows PowerShell 用 `& "$HOME\.local\bin\llm-hud.exe" --version`。如果结果不同，核对 PATH、旧版脚本和 MCP 注册的绝对路径。
- **安装器拒绝覆盖原文件**时，先核对原文件归属及 `LLM_HUD_INSTALL_DIR` 和 `LLM_HUD_BIN_DIR`。请保留尚未确认归属的文件，必要时另选空目录部署。

## 2.0.1 起的写入保护

| 现象 | 处理办法 |
| --- | --- |
| 无法确定绝对配置路径 | 核实 `HOME` 或 `USERPROFILE` 和[配置覆盖变量](installation.md#主目录和工作目录)。不要在项目目录里手动创建替代的恢复记录 |
| 检测到文件在写入前发生变化 | 检查是否有人调整了权限、编辑内容或更换符号链接。确认目标无误后重新预览 |
| 预检提示文件超过 32 MiB | 上限分别适用于客户端配置、恢复记录和事务日志。格式化或转义可能增加大小。先备份，检查异常膨胀的字段，不要截断原文件 |
| JSON 出现重复键或不合法的 Unicode 转义 | 用生成配置的工具修复源文件后再预览，避免在不了解原值时替换字符 |
| 2.x 程序无法执行 | 核对文件归属。对受管的同一程序，可从另一份经过校验的发行文件执行 `self-install` 修复属主执行权限 |
| Codex 有记录但无法撤回 | 对照 [`recovery_status`](compatibility.md#201-的恢复状态) 中的 `codex` 和 `codex-footer`。`recovery` 为空并不代表磁盘上没有备份 |

## Kiro 回退

若在 2.0.0 中重装过 Kiro，且首次接入之后添加过时间、日期等开关，1.3.0 可能报告 `original_segments` 与 `original_present` 不一致。先保留当前 `cli.json`、`providers/kiro.json` 及同名事务日志，不要用 `--forget` 清理。

- 仍使用已发布的 2.0.0 时，在相同配置路径下用 2.0.0 执行 `llm-hud uninstall --provider kiro`，确认自己的开关保留，再回退并按需接入。
- 使用 2.0.1 或 2.0.2 时，先执行 `llm-hud install --provider kiro --dry-run`，核对目标后执行 `llm-hud install --provider kiro` 修复记录并保留当前非受管开关。用 `llm-hud doctor --provider kiro --json` 核实恢复状态。若仍报告冲突，先检查备份，不要强行覆盖。

## 升级时拒绝覆盖启动器

出现 `refusing to replace unmanaged launcher` 时，先检查安装目录和目标文件是否正确。对于 1.x 的 Shell 启动器，2.0.2 会核对 `.llm-hud-launcher-state.json` 中的版本与路径，以及旧版生成的完整启动命令。添加过 Python 参数、修改过分发路径或丢失归属记录时，程序会停在替换之前。

请保留原脚本和运行时，核对脚本中的自定义逻辑。可以先将 `LLM_HUD_BIN_DIR` 指向一个新的绝对目录，用 `--binary-only` 单独部署，再用新文件的完整路径执行 `--version` 和 `install --dry-run`。迁移前还应检查旧的 MCP 注册和命令路径。`--forget` 无法处理启动器归属问题。

## 配置发生冲突

**优先保留备份。** 发生冲突后先停止同时写配置的程序，另存当前配置和 LLM HUD 状态目录。默认恢复记录位于 `~/.config/llm-hud/providers/<名称>.json`。可能还存在同名的 `.journal.json` 事务日志。不要把原始文件发到 Issue 内，原配置可能包含自定义命令和私有路径。

1. 核对当前环境与安装时的 `CLAUDE_CONFIG_DIR`、`CODEX_HOME`、`KIRO_HOME`、`LLM_HUD_HOME` 和 `LLM_HUD_STATE_DIR`。若目录发生变化，先在原环境解除集成，再切换目录安装。
2. 如果报上次操作中断，先看日志属于哪项操作。普通集成用 `llm-hud install --provider <名称>` 或 `llm-hud uninstall --provider <名称>` 重试。若只有 `codex-footer.journal.json`，用 `llm-hud codex-footer restore` 恢复。若同时有 `codex.journal.json` 和 `codex-footer.journal.json`，两项操作会相互阻止。请保留日志和配置，停止自动重试，按备份核对。预览不会执行恢复。若报状态格式比当前版本新，请先换回能读取该状态的版本。
3. 如果手工改过受管字段，先对比记录中的原配置、安装后的值和当前值。希望恢复原配置时，保留自己新增的内容，核对后将受管字段恢复成安装后的值，再运行单项卸载。Codex 使用内联表或带转义的键时，必要时先改写成等价的普通 `[tui]` 表，避免重复定义。
4. 若能证明字段已经完全恢复，单项卸载也会清理相应恢复记录。Kiro 和 Codex 会保留能安全识别的非受管新增项。恢复针对配置值，JSON 缩进、受管数组中的注释、空文件或空表可能与安装前不同。

示例只恢复 Claude，其他可用名称为 `codex`、`agy` 和 `kiro`。

```bash
llm-hud uninstall --provider claude
```

### 确定放弃自动恢复时

只有在已经手工处理配置、确认不再需要自动恢复，并备份了原记录后才使用 `--forget`。它删除指定客户端的恢复记录和待处理日志，**保留现有配置，包括可能仍指向 LLM HUD 的命令**。

```bash
llm-hud uninstall --provider claude --forget
```

从 1.1.0 起必须显式指定范围。旧版 1.0.0 中单独使用 `--forget` 会丢弃所有客户端的备份。只有确实要放弃全部普通集成的备份才指定 `--provider all`。**`--provider codex` 和 `--provider all` 都不会删除独立的 `codex-footer.json` 及其日志**，请使用 `llm-hud codex-footer restore` 处理底栏选择。

## 完整移除

1. 如果用过 1.2.0 引入的 `codex-footer enable` 或 `codex-footer native`，先执行 `llm-hud codex-footer restore`。它会恢复第一次切换前的选择，仅移除本项目新建的注册。若遇到冲突，保留 `providers/codex-footer.json` 及对应日志，核对 `tui.status_line_provider` 和 `mcp_servers.llm-hud` 的改动后重试。如果手动注册过 [Codex MCP 底栏](compatibility.md)，先在 `/statusline` 切回默认或之前的提供方，再移除自己的 MCP 注册。停止前台 watch。普通卸载不会代管手动注册的服务。
2. 执行 `llm-hud uninstall`，它会尝试恢复所有受管客户端，包括已从 PATH 移除的客户端。若有冲突或错误，先按上文处理。核对各配置文件，确认不再指向即将删除的启动器。
3. 确认默认程序 `~/.local/bin/llm-hud`（Windows 为 `llm-hud.exe`）属于本项目后，移除该文件。若由包管理器安装，使用相同的包管理器卸载。不要删除共享的程序目录。
4. `~/.local/share/llm-hud/go-backups` 可能存有旧程序，决定不再回退后才清理。2.x 全新安装只有升级锁和可能存在的备份，不依赖 1.x 的目录标记。若从 1.x 升级，先核实旧运行时不再使用，避免误删源码或其他文件。
5. 清理 `~/.config/llm-hud` 前，保留仍需使用的 `config.json` 和恢复记录。使用自定义目录时替换为实际路径，`LLM_HUD_CONFIG` 也可能指向其他位置。
