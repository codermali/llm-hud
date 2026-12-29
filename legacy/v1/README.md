# LLM HUD 1.3.0 · Python 兼容性基线

这里保留 1.3.0 的 Python 运行时、安装脚本与构建元数据，供[升级测试](../../scripts/test_upgrade.py)和回归测试使用。当前用户请参阅 [Go 版安装说明](../../README.md)。

检查旧版时只使用临时目录。旧版安装脚本会自动配置检测到的客户端，传入 `--dry-run` 也不能阻止写入。不要在个人配置目录里运行本目录的安装脚本。

- [1.3.0 发布说明](https://github.com/codermali/llm-hud/releases/tag/v1.3.0)
- [原版文档与源码](https://github.com/codermali/llm-hud/tree/v1.3.0)
- [MIT 许可证](LICENSE)与 [Tomli 许可证](src/llm_hud/_vendor/tomli/LICENSE)
