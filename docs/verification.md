# 从 1.3.0 到 2.0.1 的变更与验证

[文档目录](README.md) · [安装与升级](installation.md) · [兼容性记录](compatibility.md) · [问题排查](recovery.md)

**当前正式版为 [2.0.1](https://github.com/codermali/llm-hud/releases/tag/v2.0.1)。** 判断本机版本请运行 `llm-hud --version`。仓库、公开发行文件和本机 PATH 里的程序可以处于不同版本。

## 设计决策与交付结果

| 阶段 | 决定与结果 | 复查入口 |
| --- | --- | --- |
| 1.3.0 基线 | Python 版已有只读安装预览、离线样例、显示偏好、脱敏诊断及可逆配置 | [历史发行说明](releases/1.3.0.md) · [旧版测试基线](../legacy/v1/README.md) |
| 重新设计 | 评估过保留 Python 和改用原生程序两条路线。最终选择 Go，保留按客户端能力接入的方式，减少安装时对本机解释器的依赖 | [设计对照及与 agy 的讨论](reviews/2026-12-29.md) |
| 2.0.0 | 命令行、客户端配置、渲染、诊断、Codex MCP 和独立额度面板迁至 Go，提供三个系统各两种架构的程序 | [发行说明及启动耗时](releases/2.0.0.md) |
| 2.0.0 审查 | 复现 17 项问题。优先处理主目录缺失时写错位置，以及 Kiro 重装后旧版无法撤回 | [原始实验与优先级](reviews/2026-12-29-v2.0.0.md) |
| 2.0.1 | 逐项修复并复审。首轮静态审查对 05 和 11 提出补充意见，补测 Codex 中断恢复和 Windows 原生子进程后通过 | [逐项结果与测试文件](reviews/2026-12-29-v2.0.0-fixes.md) · [版本说明](releases/2.0.1.md) |

设计评审里的交互式选择、显式串联开关和后台刷新属于提案。当前用 `--binary-only` 只部署程序，`--provider` 限定目标。不带选项的安装脚本会配置所有检测到的受管客户端。Claude 和 Antigravity 可能继续运行已有命令，预览会提示是否串联。Codex 默认使用原生底栏，图形底栏和账号多组面板按需启用。Kiro 使用原生开关，Kimi 只检测。

## 验证覆盖了什么

| 证据 | 可以确认的范围 |
| --- | --- |
| [Go 测试和历史回归](https://github.com/codermali/llm-hud/actions/runs/52468076468) | 发行提交通过 Linux、macOS 和 Windows 检查。本机另运行 Go 竞态检测、6 项安装与升级检查、462 项以 Python 旧版及辅助脚本为主的回归测试 |
| [问题复查](reviews/2026-12-29-v2.0.0-fixes.md#验证范围) | 对照 71 组观测记录。其中包括 64 组配置往返、81 个列宽、12 次并发操作。这些是不同维度，不能相加当作独立测试总数 |
| [客户端检查](https://github.com/codermali/llm-hud/actions/runs/52468096167) | 五客户端配置检查、Linux 上 Claude 和 Kimi 的交互、Windows 上 Codex 底栏切换。交互用本机测试服务或离线配置，不能验证真实订阅余额 |
| [正式发行](https://github.com/codermali/llm-hud/actions/runs/52470590036) | 公开发行版包含六个原生程序、安装脚本、校验清单和第三方许可。三平台安装与恢复测试通过，实际执行的架构见[分平台记录](compatibility.md#llm-hud-201) |

在 macOS 上还使用 1.3.0 和 2.0.0 正式发行文件验证了升级与撤回。Kiro 的兼容性案例使用临时配置和替身命令。若此前受 2.0.0 影响，单独替换程序不会改写恢复记录，需按 [Kiro 回退说明](recovery.md#kiro-回退)核对。

## 如何理解覆盖率

跨包语句覆盖率统计本次 Go 测试执行过的项目语句占比。例如，命令行测试调用配置包时，该包被执行的部分也计入统计。同一段代码执行多次只算一次。

以下结果来自两个标签的干净源码，在同一台 macOS ARM64 机器上使用 Go 1.26.12 复测。各格为“已执行语句 / 可执行语句”。

| 包 | 2.0.0 | 2.0.1 | 2.0.1 未覆盖语句 |
| --- | ---: | ---: | ---: |
| 命令行、诊断与安装 `cmd/llm-hud` | 377 / 684（55.1%） | 454 / 717（63.3%） | 263 |
| 数据解析与显示 `internal/hud` | 447 / 492（90.9%） | 484 / 522（92.7%） | 38 |
| 客户端集成 `internal/integration` | 625 / 828（75.5%） | 896 / 1,109（80.8%） | 213 |
| 存储 `internal/store` | 91 / 127（71.7%） | 107 / 147（72.8%） | 40 |
| JSON 与数值 `internal/values` | 65 / 68（95.6%） | 92 / 98（93.9%） | 6 |
| **项目合计** | **1,605 / 2,199（73.0%）** | **2,033 / 2,593（78.4%）** | **560** |

覆盖率提升 **5.4 个百分点**。项目可执行语句净增 394 条，未覆盖语句从 594 条降到 560 条。合计按语句数加权。78.4% 只回答哪些代码被执行过，不能表示测试通过率、分支覆盖率或程序正确率。

普通 `go test -cover ./...` 默认按被测包统计。此前记录的 2.0.0 默认口径为 69.8%，与跨包口径不同。这里没有合并外部 Python 脚本、真实终端或其他系统的覆盖数据。例如 Windows 专用代码不会纳入 macOS 构建的分母。

### 复测方法

在对应版本的仓库根目录运行。对照历史版本可以分别解包 `git archive v2.0.0` 和 `git archive v2.0.1`，无需切换正在开发的工作区。

```bash
mkdir -p build
go version
go env GOOS GOARCH
go test -count=1 -coverpkg='github.com/codermali/llm-hud/v2/...' -coverprofile=build/module.cover ./...
go tool cover -func=build/module.cover
go tool cover -html=build/module.cover -o build/coverage.html
```

以 `go tool cover -func` 最后的 `total` 为准。打开 `build/coverage.html` 查看具体代码。新测试优先验证诊断失败、写入中断和恢复结果，不以单一覆盖率数字作为发布条件。
