# 排查、恢复与卸载

先运行 `llm-hud doctor`，记下对应客户端的检查结果和配置路径。若找不到命令，默认托管安装可用 `~/.local/bin/llm-hud doctor`。向他人提供输出前请隐去用户名、项目路径等私有信息。

## 已配置，为什么底栏没有变化

| 症状 | 先检查 |
| --- | --- |
| Claude 或 Antigravity 没有 HUD | 重新打开客户端，核对用户配置目录、启动器是否存在，以及工作区是否可信。Claude 在未信任目录中不会运行命令。Antigravity 连续失败时可在排除问题后使用 `/statusline enable` |
| Codex 仍显示另一个底栏 | 在当前会话执行 `/statusline` 查看提供方。需要原生字段时选 Default status line。再检查用户基础配置、profile 与项目级配置中的字段列表 |
| Codex 显示 MCP 初始化失败 | 用 `codex mcp list` 核对注册名称、路径及参数，确认 `llm-hud mcp --help` 可用。先切回默认提供方再移除错误的注册 |
| 只有周额度或没有条形图 | 先核实客户端是否提供相应窗口。Codex 可运行 `llm-hud watch codex --once --no-color`，Claude 使用 `/usage`，Antigravity 使用 `agy usage`。新会话首次收到响应前可能没有统计值 |
| Kiro 没有 Credits | 检查套餐是否显示该项，以及工作区设置。运行 `kiro-cli settings chat.statusLine.tui --format json`，精简界面将 `tui` 换为 `lite` |
| Kimi 显示 builtin | 这是预期结果。LLM HUD 不接管 Kimi 工具栏 |
| 安装器报告部分失败 | 运行时和已成功配置的客户端会保留。按具体错误排查后，用 `llm-hud install --provider <名称>` 只重试失败项 |

客户端的最低版本、账号条件和验证范围见[兼容性说明](compatibility.md)。

## 配置发生冲突

**优先保留备份。** 发生冲突后先停止同时写配置的程序，另存当前配置和 LLM HUD 状态目录。默认恢复记录位于 `~/.config/llm-hud/providers/<名称>.json`。可能还存在同名的 `.journal.json` 事务日志。不要把原始文件发到 Issue 内，原配置可能包含自定义命令和私有路径。

1. 核对当前环境与安装时的 `CLAUDE_CONFIG_DIR`、`CODEX_HOME`、`KIRO_HOME`、`LLM_HUD_HOME` 和 `LLM_HUD_STATE_DIR`。若目录发生变化，先在原环境解除集成，再切换目录安装。
2. 如果报上次操作中断，保留日志，使用同一客户端的 `install` 或 `uninstall` 进行恢复。若报状态格式比当前版本新，请先换回能读取该状态的版本。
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

从 1.1.0 起必须显式指定范围。旧版 1.0.0 中单独使用 `--forget` 会丢弃所有客户端的备份。更新自动化脚本时，只有确实需要放弃所有记录才显式指定 `--provider all`。

## 完整移除

1. 如果用过 1.2.0 引入的 `codex-footer enable` 或 `codex-footer native`，先执行 `llm-hud codex-footer restore`。它会恢复第一次切换前的选择，仅移除本项目新建的注册。若遇到冲突，保留 `providers/codex-footer.json` 及对应日志，核对 `tui.status_line_provider` 和 `mcp_servers.llm-hud` 的改动后重试。如果手动注册过 [Codex MCP 底栏](compatibility.md)，先在 `/statusline` 切回默认或之前的提供方，再移除自己的 MCP 注册。停止前台 watch。普通卸载不会代管手动注册的服务。
2. 执行 `llm-hud uninstall`，它会尝试恢复所有受管客户端，包括已从 PATH 移除的客户端。若有冲突或错误，先按上文处理。核对各配置文件，确认不再指向即将删除的启动器。
3. 使用默认托管安装时，只删除 `~/.local/bin/llm-hud` 这个启动器文件。确认 `~/.local/share/llm-hud` 是含 `.llm-hud-install-root` 标记的独立托管目录后，才可清理该目录。确认不再需要备份后，可清理 `~/.config/llm-hud` 中本项目的状态。
4. 使用自定义目录时替换为实际路径。不要删除共享的 `LLM_HUD_BIN_DIR`。源码模式将 `LLM_HUD_INSTALL_DIR` 指向 Git 检出目录时，保留整个源码目录。使用包管理器安装的程序由相应包管理器移除。
