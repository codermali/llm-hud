# LLM HUD 维护者文档

本文说明程序部署、配置恢复和版本发布的维护约定。用户安装与日常操作见仓库根目录的 [`README.md`](../README.md)，开发命令见 [`CONTRIBUTING.md`](../CONTRIBUTING.md)。

## 运行时架构

2.x 由 `cmd/llm-hud` 构建单一 Go 可执行文件。普通用户运行、安装设置和撤回配置不依赖 Python。`legacy/v1` 保存可运行的 1.3.0 对照实现，不能被 Go 产品调用。旧的 marker、activation、稳定控制层和启动器协议只适用于旧版运行时，禁止在升级时清理它们。

安装脚本在任何写入前校验参数。发行脚本内嵌标签，下载与平台相符的可执行文件和同一标签的 `SHA256SUMS`。下载路径会校验摘要和版本。`LLM_HUD_LOCAL_BINARY` 是测试用的本地可信文件入口，不经过远程清单校验。源码脚本在本地编译。仅使用可信的发行目录或本地程序。

`self-install` 使用安装目录的更新锁，识别 Go 构建信息或旧版托管启动器与归属记录，拒绝覆盖其他程序。2.0.2 按 1.x 的 64 KiB 上限、绝对解释器路径、引用规则、`-I -B` 参数和分发路径核对整个 Shell 脚本。归属记录必须是 schema 1 且路径匹配。校验过程不执行旧脚本。升级前把被替换的文件保存在 `go-backups/<sha256>/`。新文件在目标目录内暂存和替换，版本自检失败时尝试还原之前的文件。程序部署和客户端配置独立，已完成的客户端不会因其余客户端失败而撤回。Windows 使用 `llm-hud.exe`，MCP 直接注册可执行文件。升级时先关闭仍在使用旧文件的终端。

## 磁盘与状态 ABI

Go 和 v1.3.0 共享客户端配置、恢复记录和事务日志。跨版本检查使用 `scripts/test_upgrade.py` 在临时 HOME 中验证保留配置和反向恢复。Claude 观测缓存仍位于 `observations/claude.json`，保留近七天内每个窗口最多六次不同读数。它只提供本机观测时长，损坏或无法写入时可以丢弃。

2.0.2 是下一轮升级验证的起点。本轮从 2.0.1、2.0.0 和 1.3.0 升级的结果见[正式包验证记录](compatibility.md#llm-hud-202)。`tests/test_state_abi.py` 中的 `PREVIOUS_RELEASE_WRITES` 与 `CURRENT_WRITES` 固定的是 Python 实现的历史约定。Go 的实际读写约束由 `internal/integration` 和跨版本恢复测试校验。

- Claude 读取 schema 1、2，写 schema 2；
- Codex 原生底栏和可选的 `codex-footer` 各自读取并写 schema 1。两者共用写锁，各自保存恢复记录和事务日志。
- Antigravity（`agy`）与 Kiro（`kiro`）均读取并写 schema 1；
- provider transaction journal 使用 schema 1。

保留旧版 Python 的格式常量作为固定对照。每次 Go 版发布后，用已经发布的二进制复查新版本能否读取上一版的状态，更新 `internal/integration` 的格式测试和 `scripts/test_upgrade.py` 的升级场景。提升写入格式时继续读取上个正式版本的状态。遇到未知的未来格式，HUD 应继续渲染，常规 `install` 和 `uninstall` 应拒绝覆盖并保留原文件。

从 1.1.0 起，放弃普通集成的恢复记录必须显式指定 `uninstall --provider <名称> --forget`。其中 `--provider all` 只覆盖普通集成，不触及独立的 Codex 底栏记录和日志。

### 2.0.1 和 2.0.2 的恢复约定

- Kiro 首次原值与最新非受管字段分开保存。2.0.0 曾把后加的开关放入 `original_present=false` 的记录，重装时清理这种矛盾，撤回从当前文件保留用户开关。
- Codex 原生字段只管理五项。重新安装保持初始记录，按当前列表保留用户的增删。无法确定原顺序时拒绝写入。Codex 新卸载日志可包含 `restored_status_line`，用于区分写入后中断与外部编辑。旧日志按原字段和顺序保守判断。
- 预览和正式安装共用写前校验。客户端配置、恢复记录与事务日志各自不得超过 32 MiB，拒绝会造成有损转换的 Unicode 转义。POSIX 写入前复核权限，替换内容相同的已确认归属程序时可修复执行位。
- 在客户端回调中收到的数据只绑定当前输入。委托命令完成后重新判断过期。旧命令只能启动随本次回调结束的子进程，Unix 使用独立进程组，Windows 使用作业对象。

## 显示配置与诊断

- `internal/hud/style.go` 校验[外观文件](appearance.md)，当前为 schema 1。该文件归用户维护，安装和卸载都不写它。运行时读取失败时回退到默认样式，`preview` 和 `doctor` 则报告错误。
- `internal/hud/preview.go` 使用合成输入，复用客户端快照解析和渲染逻辑。预览不得执行原状态栏命令、启动客户端或写入观测缓存。`doctor --live` 的样本回放独立使用默认样式。
- [`doctor --json`](compatibility.md#机器可读诊断) 与[兼容性报告](../CONTRIBUTING.md#兼容性报告)是两个独立的 JSON 格式，当前各为 schema 1。前者以 `providers` 数组记录诊断，后者以 `clients` 对象记录测试证据。保留字段白名单，避免写入命令原文、配置路径和账号数据。

## Provider 配置安全

Claude、Codex、Antigravity（`agy`）与 Kiro（`kiro`）的安装状态记录原配置、安装后配置和 schema。安装/解除集成遵循以下原则：

- 只修改受管字段，保留无关 JSON/TOML 内容和可保留的格式（若 JSON 配置文件在任意层级包含重复键，与 TOML 一样拒绝解析与覆盖以防静默丢数据）；
- 普通安装和卸载通过每个客户端的写锁串行化，Codex 两种底栏操作共用写锁。`install --dry-run` 只读计算候选配置，不获取写锁，遇到未完成事务时保留日志；
- 写 provider 配置前比较初始目标和内容，发现可观察到的外部改动时拒绝覆盖；
- 普通跨平台文件系统没有让不合作的外部编辑器参与同一原子 CAS 的机制，因此不能宣称完全消除了最终检查到 `os.Rename` 之间的竞争窗口；
- transaction journal 用于恢复 LLM HUD 自身在 state/config 两步写入间发生的受控中断；恢复前会先校验现有 state 与 journal 内 state 的 schema 版本和目标配置路径，遇到未来 schema 或配置目录已切换时一律 fail closed 并保留原状态与 journal。

Claude 与 Antigravity 可能委托安装前已有的 status-line 命令，但该命令是不受信任的外部进程，必须保留超时、失败隔离与 `LLM_HUD_DELEGATING=1` 单层递归熔断（Antigravity 在连续失败 30 次后会停用自定义状态栏，因此委托超时必须小于其 5 秒上限）；Antigravity 启动时会自动剥离等于默认值的 `statusLine` 字段，状态比较必须兼容这一规范化结果。Codex TOML 修改保持 fail-closed：无法证明只改变目标字段时宁可拒绝写入。Kiro 只合并受管的 `usage`、`credits` 与 `sessionCredits` 状态栏布尔开关并保留非受管字段；Codex 与 Kiro 的中断 journal 恢复均按受管字段投影判定，确保中断后用户修改非受管字段不会导致原始恢复快照丢失。

## 客户端兼容性

`integration.Clients` 统一声明可执行文件、接入模式、指标、可选命令和有依据的基础版本门槛。加入客户端时应同步更新注册表、[兼容性说明](compatibility.md)与离线样本。基础版本检测只用于诊断。受管客户端可在 CLI 安装前预配置。Kimi 使用内置工具栏，显式安装或预览时仅检测命令是否可用。

Codex 的原生设置、MCP 服务和前台 watch 独立。安装器只管理 `tui.status_line`。用户可以手动管理 MCP 注册和 `status_line_provider`。仅显式的 `codex-footer` 命令会切换它们。该命令复用 Codex 配置锁，单独使用 `codex-footer.json`（schema 1）和同名事务日志。记录仅保存原选择、目标选择以及工具创建的注册，禁止删除用户手动添加的服务。服务仅消费当前资源请求的快照，不能从其他会话或额度组补数，也不能主动再开 App Server。协议变更应覆盖资源发现、缺失字段、切换线程、超长消息和 EOF 退出。

`clients.yml` 每周一 UTC 02:17 执行，也支持手动选择检查范围。macOS 在临时 HOME 中检查 Homebrew 安装的五个客户端，Windows 通过 ConPTY 运行指定版本的 Codex，Linux 用公开 npm 客户端和回环服务检查 Claude Code 与 Kimi 的终端行为。各作业输出摘要与脱敏 JSON，工件保留 30 天。该任务独立于发布门槛。

更新兼容性表前，核对报告里的提交、版本、系统及实际通过的检查。不同分发渠道的版本可能不同。分开记录真实界面、配置读回、样本回放和账号验证。作业未获取运行器就被取消时，先查注释，再重试受影响作业，不据此判定客户端不兼容。

## 仓库与持续集成

GitLab `origin` 是主仓库，通过推送镜像同步到 GitHub。该项目关闭 GitLab CI/CD 和 Auto DevOps，测试和发布统一由 GitHub Actions 执行。推送后按提交 SHA 核对镜像和检查结果，GitLab 接收推送时还没有 GitHub 的测试结果。

- [test](https://github.com/codermali/llm-hud/actions/workflows/test.yml) 检查分支推送和拉取请求。仅改动根目录的 `README.md`、`CONTRIBUTING.md` 或 `docs/` 下的 Markdown 时，在 Linux 检查版本链接、相对链接的目标文件及下载失败处理。混合改动、新建分支、强制推送或无法确定差异时运行完整测试。
- 完整测试覆盖 Linux、macOS、Windows、Go 竞态检测、旧版回归和升级恢复。日常推送和拉取请求使用 macOS 15 Intel，手动运行 `test` 和发布标签使用 macOS 15 ARM64。两种架构执行相同的测试。
- 同一分支或拉取请求的新一轮完整测试会取消旧的同类作业。纯文档更新不会取消之前的代码测试。
- [Client compatibility](https://github.com/codermali/llm-hud/actions/workflows/clients.yml) 按上节的计划独立运行。[release](https://github.com/codermali/llm-hud/actions/workflows/release.yml) 收到 `v*` 标签时始终复用完整测试，通过后才构建和发布。

## 发布前检查

2.x 的版本号唯一来源是 `cmd/llm-hud/VERSION`。构建工作流固定使用 Go 1.26.12，更新工具链时同步核对测试、兼容检查和发布工作流。保留历史 fixture 中的版本。

1. 核对版本、用户文档、升级范围与已知限制。逐项复核下方的[文档同步清单](#文档同步清单)。
2. 执行 `make check`、`go test -race ./...`、`python3 -B -m unittest discover -s tests -t . -q`。用隔离的五客户端和终端检查确认实际覆盖范围。
3. 执行 `sh scripts/build_release.sh`，在 `build/release/v<版本>/` 检查六个原生程序、`install.sh`、`NOTICE.txt` 和 `SHA256SUMS`。用 `sh scripts/smoke_release.sh <发行目录>` 测试本地安装、预览、重装和恢复。
4. 将版本号和对应发布文档合并为一个独立提交。再次确认工作树干净，`HEAD` 正是准备打标签的提交。
5. 把 main 只推送到 GitLab `origin`，确认 GitLab main 到达目标提交。
6. 等待镜像把 main 同步到 GitHub，并确认目标提交的完整测试全部通过。如果该提交只运行了文档检查，在 GitHub Actions 中手动运行 `test`，核对运行的 SHA 与目标提交一致。
7. 创建与代码版本完全一致、精确指向该提交的 annotated tag，例如 `vX.Y.Z`，只推送到 GitLab：

   ```bash
   git tag -a vX.Y.Z -m "LLM HUD X.Y.Z"
   git push origin refs/tags/vX.Y.Z
   ```

8. 确认镜像把同一 tag object 同步到 GitHub。不要在镜像尚未完成或报错时绕过既定流程直接推 GitHub。
9. GitHub release workflow 成功后，核对 Release、latest 链接和九个发布资产。工作流从 `docs/releases/<版本>.md` 生成中文正文，并将相对路径转成标签链接。核对线上正文、下载链接和升级提示。
10. 用正式包在隔离目录验证全新安装、从上一版升级、预览、诊断和恢复。核对原始配置、独立底栏记录和显示偏好。将实测结果记入兼容性文档，按上文推进下一轮的状态兼容基线。

Release 工作流核对标签与 `VERSION`，复用测试工作流，只构建一次。在 Linux、macOS 和 Windows Git Bash 里安装同一批发行文件，各平台只运行相符的架构。发布前再校验清单。交叉编译的成功不表示所有架构均已实际运行。

## 文档同步清单

1. **定位版本。** 比较 `cmd/llm-hud/VERSION`、源码构建产物的 `--version`、正式标签、GitHub 最新正式版和两个远端的主分支。区分本机 PATH 里的旧程序、仓库源码和公开发行文件。
2. **核对入口。** 首页、文档目录、安装页和 `docs/releases/<版本>.md` 要使用同一版本的下载链接。按实际 CLI 参数区分只部署、只读预览、指定目标和批量接入。旧版说明保留原版本号，并指向当前升级指南。
3. **核对行为。** 检查五种客户端接入、配置路径、外观优先级、诊断字段和退出码、两份 Codex 恢复记录、旧脚本与 Kiro 回退条件。运行 `scripts/test_upgrade.py` 中的下载失败测试，并在临时 HOME 中验证成功路径。
4. **核对证据。** 标明验证的提交、环境和未测范围。更新[覆盖率与实测记录](verification.md)时保留运行命令和分母。给历史审查加后续结果入口，保留原复现记录。
5. **发布后回读。** 核对 Release 正文、固定标签和 latest 安装脚本、九个文件的名称与摘要。Release 正文由标签时的文档生成，后续只更新主分支不会自动改动已发布页面。正文若引用后补的验证结果，要确认目标提交中存在对应章节。文档勘误保留标签、发行文件和版本归属。

## 发布说明

每个 Release 至少说明：

- 一句话摘要；
- 新增功能、行为变化和修复内容；
- 用户可见的兼容性变化；
- 升级注意事项；
- 已知问题。

版本历史以 GitHub Releases 为准。只有在确定会持续维护时才增加独立 `CHANGELOG.md`，避免两份历史漂移。
