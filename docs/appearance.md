# 调整 HUD 外观

[返回首页](../README.md) · [客户端差异](compatibility.md) · [配置路径](installation.md)

需要 LLM HUD 1.3.0 或更高版本。尚未安装时，可在仓库根目录用 `./bin/llm-hud` 代替 `llm-hud`。

## 先看效果

```bash
llm-hud preview --columns 88 --no-color
llm-hud preview claude --columns 60
llm-hud preview agy
llm-hud preview codex
llm-hud preview codex-watch
```

不指定客户端时依次展示 Claude、Antigravity、Codex 图形底栏和 Codex 独立面板。也可用 `--provider claude` 选择。示例使用本地合成输入，无需安装客户端或登录，不执行原有状态栏命令，不写入设置、恢复记录或观测缓存。示例中的额度、路径和重置时间仅用于排版。

`--columns` 或 `--width` 接受正整数，默认使用终端宽度。Claude 示例为客户端保留四列，额外的自定义边距取决于实际客户端。Codex 示例使用可选 MCP 图形底栏的内容，换行、主题色和行数由 Codex 最终决定。Codex 原生底栏、Kiro 和 Kimi 的布局由各自客户端管理。

## 试用一份配置

将下列内容保存为 `hud-example.json`。它会隐藏目录，优先显示短期额度，缩短图形条，并让 Claude 只显示文字。

```json
{
  "schema": 1,
  "header": ["model", "provider"],
  "windows": ["5h", "ctx", "7d", "spend", "other"],
  "density": "compact",
  "colors": {"accent": "cyan", "warning": "magenta"},
  "providers": {
    "claude": {"density": "text", "show_reset": false},
    "codex": {"header": ["provider", "model"], "show_effort": false}
  }
}
```

```bash
llm-hud preview claude --config hud-example.json --columns 88 --no-color
```

```text
Opus high · Claude
5h 24% used  ctx 82% left  7d 76% used  spend 54% used
```

要长期使用，先确认实际启动器支持 `preview`，再把需要的字段合并进 `~/.config/llm-hud/config.json`。文件不存在时可自行创建。设置 `LLM_HUD_STATE_DIR` 后，默认读该目录下的 `config.json`。

查找顺序为本次预览的 `--config`、非空的 `LLM_HUD_CONFIG`、[状态目录](installation.md)下的 `config.json`。只有默认文件可以缺省。从 2.0.1 起要求 `LLM_HUD_CONFIG` 能解析为绝对路径。仅命令行 `preview --config` 可直接指定相对路径。确认客户端启动的子进程也能读到该变量。

每次渲染、MCP 资源读取或 `watch` 刷新都会重新读取文件。仅修改外观无需重装。要恢复默认样式，可取消路径覆盖并将默认文件改名备份。普通卸载保留外观文件。编辑时请避开同一目录下的 `providers/` 恢复记录。

从 2.0.0 起，窄屏下先缩短图形条，再改用文字或换行，尽量同时保留 `used`、`left` 和已启用的本机观测时长。

## 可配置项

| 字段 | 默认值 | 用途 |
| --- | --- | --- |
| `header` | `["provider","model","cwd"]` | 按数组顺序显示客户端、模型与目录。通常先列出的字段优先占用空间，多组 Codex 面板会优先保留组名 |
| `windows` | 按客户端顺序全部显示 | 选择并排序 `ctx` 剩余上下文、`5h`、`7d`、`spend` 支出和 `other` 其他周期 |
| `density` | `auto` | `auto` 按宽度调整，`compact` 最多使用五格短条，`text` 隐藏图形条。Codex MCP 的自动模式也用五格 |
| `show_effort` | `true` | 将推理强度附在模型名后 |
| `show_reset` | `true` | 允许显示重置时间。窗口过期后始终隐藏旧读数 |
| `show_age` | `true` | 允许显示 Claude 的旧读数标记，如 `·8m` |
| `color` | `true` | 允许使用颜色。`--no-color` 或非空 `NO_COLOR` 优先禁用颜色 |
| `colors` | 见下文 | 覆盖标题强调色和用量颜色 |
| `providers` | `{}` | 仅支持 `claude`、`agy` 和 `codex`。按字段覆盖全局设置，颜色按名称合并，数组整组替换 |

标题或指标可单独设为 `[]`，两者不能同时为空。预览目标 `codex-watch` 与图形底栏共用 `providers.codex`，不能写成 `providers.codex-watch`。独立面板的 `model` 位置用于额度组名称，从 2.0.1 起，多组时即使没有选中 `model`，也会保留组名。重名时附加组标识，空间不足时用短标签帮助区分。使用 2.0.0 时，窄屏下可能省略组名，建议将 `model` 放在 `cwd` 之前。

配置不会补造客户端未提供的数据。当前无任何选中字段可显示时通常用 `--` 占位。隐藏字段只影响 LLM HUD 的显示，无法限制客户端提供的数据或其他状态栏脚本。

`colors.accent` 默认让终端的客户端名称显示橙色，Codex MCP 使用主题标题色。按已用比例，`normal`、`warning`、`critical` 默认为绿色（至 40%）、黄色（41% 至 70%）和红色（超过 70%）。上下文按剩余比例反推风险。可选 `black`、`red`、`green`、`yellow`、`blue`、`magenta`、`cyan`、`white`。

配置为不超过 64 KiB 的 UTF-8 JSON 对象。`schema` 可省略，显式指定时应为整数 1。未知键、重复键、重复字段和无效值都会使整份配置失效。`preview` 和 `doctor` 会报错，实际底栏回退到默认样式**并可能重新显示目录**。共享屏幕前请先预览确认。
