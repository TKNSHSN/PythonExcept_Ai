# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-05-29

Initial release.

### Added
- `AIException` 类,通过元类劫持使 `except AIException:` 能捕获任意 `BaseException` 子类,实现对已有 `try/except` 代码的无缝兼容。
- `@ai_guard` 装饰器:把任意函数内抛出的异常路由到 AI 决策环。
- `install_hook()`:全局 `sys.excepthook` 兜底安装器。
- OpenAI 兼容的最小 LLM 客户端(`client.py`),支持 OpenAI / DeepSeek / vLLM / Ollama 等任意兼容 `/chat/completions` 协议的端点。
- 调用点指纹追踪(`context.py`):基于 `(文件,行号,异常类型,归一化消息)` 的 SHA1 指纹,用于循环中识别同一错误。
- 预处理脚本缓存(`patcher.py`):AI 写出的 fix 脚本以 `<fingerprint>.py` 存到磁盘,后续命中同指纹直接执行,跳过 LLM 调用 —— 这是省 token 的核心机制。
- 调用预算保护:每个调用点最多 `MAX_AI_CALLS_PER_SITE` 次 AI 调用(默认 3 次),超出后自动写日志升级到开发者。
- 沙箱执行:AI 生成的脚本默认在受限命名空间运行,屏蔽 `os.system` / `subprocess` / 网络;可通过 `PYEXCEPT_AI_ALLOW_UNSAFE=1` 解除。
- 事故日志:AI 决定 `abort` 时自动写入 markdown 日志到 `PYEXCEPT_AI_LOG_DIR`。
- 测试套件:5 个场景(格式恢复 / 循环去重 / 致命退出 / `except` 兼容 / 预算升级),全程使用 mock LLM,不依赖真实网络。
- README 与 pyproject.toml 元数据。

### Configuration
所有运行时配置通过环境变量提供:
- `PYEXCEPT_AI_BASE_URL`(必填)
- `PYEXCEPT_AI_MODEL`(必填)
- `PYEXCEPT_AI_API_KEY`(必填)
- `PYEXCEPT_AI_MAX_CALLS_PER_SITE`(默认 3)
- `PYEXCEPT_AI_CACHE_DIR`(默认 `./.pyexcept_ai/cache`)
- `PYEXCEPT_AI_LOG_DIR`(默认 `./.pyexcept_ai/logs`)
- `PYEXCEPT_AI_ALLOW_UNSAFE`(默认 `0`)
- `PYEXCEPT_AI_TIMEOUT`(默认 30 秒)
