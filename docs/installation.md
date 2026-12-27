# 高级安装与环境变量

[快速开始](../README.md) · [恢复与排查](recovery.md)

将下方的 `vX.Y.Z` 换成要安装的 Release 标签。

```bash
curl -fsSL https://github.com/codermali/llm-hud/releases/download/vX.Y.Z/install.sh | sh
```

也可以在本地源码目录中执行安装脚本。

```bash
./install.sh
```

安装器依次尝试 `python3.14` 到 `python3.9`，然后尝试 `python3` 和 `python`。远程安装时可用环境变量指定解释器。

```bash
curl -fsSL https://github.com/codermali/llm-hud/releases/latest/download/install.sh \
  | LLM_HUD_PYTHON=/path/to/python3.9 sh
```

| 变量 | 用途 | 默认行为 |
| --- | --- | --- |
| `LLM_HUD_PYTHON` | 固定运行 LLM HUD 的 Python | 自动寻找 Python 3.9+ |
| `LLM_HUD_INSTALL_DIR` | 版本化运行时目录 | `$HOME/.local/share/llm-hud` |
| `LLM_HUD_BIN_DIR` | 启动器目录 | `$HOME/.local/bin` |
| `LLM_HUD_STATE_DIR` | provider 恢复状态与观测缓存目录 | 当前用户 home 下的 `.config/llm-hud`。设置 `LLM_HUD_HOME` 后随之改变 |
| `LLM_HUD_CONFIG` | [显示偏好](appearance.md)文件（1.3.0 起） | 状态目录下的 `config.json`，缺省沿用默认样式 |
| `LLM_HUD_HOME` | provider 配置查找、默认状态目录和 HUD 路径缩写使用的 home | 当前用户 home。不改变 Shell 安装器从 `$HOME` 推导的运行时和启动器目录 |
| `LLM_HUD_TARBALL_URL` | 自定义源码包地址 | 与安装脚本同版本的 GitHub Release 包 |
| `LLM_HUD_CHECKSUM_URL` | 自定义 SHA-256 清单 | 默认包使用同一 Release 的清单。自定义 tarball 时必须显式设置，否则跳过校验 |
| `NO_COLOR` | 非空时禁用 `render`、`watch` 和 `preview` 的 ANSI 颜色和 MCP 底栏自定义颜色 | 未设置或为空时按终端/默认策略输出颜色（终端命令也可传 `--no-color`） |

自定义 tarball 时应同时提供对应的 checksum URL。否则不会执行 SHA-256 校验。

## 安装边界

默认安装下载与脚本同版本的发布包并校验 SHA-256。指定自定义下载地址会改变校验行为。托管安装先复制和验证运行时，完成启动器激活后，逐个配置 PATH 中检测到的客户端。激活过程遇到受控失败时会恢复原版本。客户端配置阶段若有失败，命令返回非零，已经成功的客户端配置会保留。

安装或恢复时请避免同时编辑配置。程序会在写入前再次比较配置目标和内容，发现外部修改时拒绝覆盖。并发边界见[维护者文档](maintainers.md#provider-配置安全)。

## 从源码验证当前分支

仓库根目录的启动器只运行当前检出版本。可以先运行以下只读命令检查版本和探测结果。

```bash
python3 bin/llm-hud --version
python3 bin/llm-hud providers
```

只有希望将当前源码安装到自己的环境时才执行 `./install.sh`。它会配置所有检测到的客户端。贡献者可以先用[隔离检查](../CONTRIBUTING.md)验证改动。

## 预览客户端配置

从 1.3.0 起，运行以下命令可在配置客户端之前检查将要修改的字段。尚未安装时，可在仓库根目录用 `python3 -B bin/llm-hud` 代替 `llm-hud`。

```bash
llm-hud install --dry-run
llm-hud install --provider claude --dry-run
```

默认检查检测到的客户端。显式指定客户端也能查看预配置计划。输出包含目标路径、受管字段、恢复记录的处理方式和可能的冲突。源码启动器与已安装启动器的路径不同，预览可能提示更新命令。请使用准备执行正式配置的同一个启动器预览。

- `[planned]` 表示将新增或调整受管值或恢复记录。
- `[unchanged]` 表示这些值已匹配。正式安装仍可能重新序列化文件。
- `[builtin]` 表示保留 Kimi 内置工具栏。
- `[conflict]` 或 `[error]` 会返回非零。遇到中断事务时保留原始记录，按[恢复指南](recovery.md)处理。

预览不会获取写锁、创建目录、运行旧命令或恢复事务。它反映读取时的状态，无法保证随后有写权限或文件未被并发修改。正式安装会重新检查。`--dry-run` 属于 `llm-hud install`，直接运行 `install.sh` 会安装程序并写入客户端配置。
