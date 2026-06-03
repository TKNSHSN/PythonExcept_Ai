# PythonExcept_Ai

> try/except写法保证Robustness？那写的程序遇到问题让ai处理岂不是更能保证此程序无需人为干预了？
>
> 
>
> AI 驱动的「即插即用」Python 异常处理库。把 `try/except` 交给 AI 决策:能恢复就继续,能修就写脚本,救不了就生成日志再退出。

## 特性

- **无缝兼容**:`except AIException:` 借助元类劫持,可以捕获任意 `BaseException` 子类,旧代码不用改一行。
- **AI 决策环**:异常发生时把 traceback + 局部变量 + 源代码窗口交给 LLM,模型返回结构化 JSON 决定 `continue` / `write_prehandler` / `abort`。
- **省 token 的预处理脚本缓存**:同一个调用点重复抛错时,AI 写出的修复脚本会缓存到 `cache/<指纹>.py`,下次直接本地执行,不再走网络。
- **调用预算保护**:每个调用点最多 `MAX_AI_CALLS_PER_SITE`(默认 3)次 AI 调用,超出自动升级写日志,避免热循环烧光配额。
- **沙箱执行**:AI 生成的脚本默认在受限命名空间运行,屏蔽 `os.system` / `subprocess` / 网络,可通过环境变量解除。
- **三种集成姿势**:显式 `except AIException`、`@ai_guard` 装饰器、`install_hook()` 全局兜底。
- **OpenAI 兼容端点**:只要 `/chat/completions` 协议一致即可,OpenAI / DeepSeek / vLLM / Ollama 都能用。

## 安装

```bash
pip install -e .
```

依赖:`httpx>=0.27`,开发依赖 `pytest>=8.0`。

## 快速开始

```bash
export PYEXCEPT_AI_BASE_URL=https://api.openai.com/v1
export PYEXCEPT_AI_MODEL=gpt-4o-mini
export PYEXCEPT_AI_API_KEY=sk-...
```

### 显式捕获

```python
import json
from pyexcept_ai import AIException

try:
    data = json.loads(raw_text)
except AIException as e:
    data = e.handle(fallback={})
```

### 装饰器

```python
from pyexcept_ai import ai_guard

@ai_guard
def parse_all(files):
    for path in files:
        yield json.loads(open(path).read())
```

### 全局兜底

```python
from pyexcept_ai import install_hook
install_hook()
```

## 配置(环境变量)

| 变量 | 作用 | 默认 |
|---|---|---|
| `PYEXCEPT_AI_BASE_URL` | OpenAI 兼容端点 | (必填) |
| `PYEXCEPT_AI_MODEL` | 模型名 | (必填) |
| `PYEXCEPT_AI_API_KEY` | API 密钥 | (必填) |
| `PYEXCEPT_AI_MAX_CALLS_PER_SITE` | 单一调用点 AI 调用上限 | `3` |
| `PYEXCEPT_AI_CACHE_DIR` | 预处理脚本缓存目录 | `./.pyexcept_ai/cache` |
| `PYEXCEPT_AI_LOG_DIR` | 事故日志目录 | `./.pyexcept_ai/logs` |
| `PYEXCEPT_AI_ALLOW_UNSAFE` | 解除沙箱限制 | `0` |
| `PYEXCEPT_AI_TIMEOUT` | LLM 请求超时(秒) | `30` |

## 工作原理

```text
   异常
    │
    ▼
┌─────────────────────────────┐
│ 1. 算调用点指纹              │  (file, line, type, normalized_msg) → SHA1
│ 2. 看 cache/<指纹>.py 是否在 │
└─────────────────────────────┘
           │ 是               │ 否
           ▼                  ▼
   执行缓存脚本           是否超过 AI 调用预算?
           │                  │ 是 → 写日志,raise
   成功 → 返回结果           │ 否
   失败 → 进入 AI 分支       ▼
                       请求 LLM,拿到 JSON 决策
                       ┌──────────────────────┐
                       │ continue → 返回值     │
                       │ write_prehandler → 落 │
                       │   盘 + 立即执行       │
                       │ abort → 写日志 raise  │
                       └──────────────────────┘
```

## 项目结构

```
src/pyexcept_ai/
├── __init__.py          # 公共 API
├── config.py            # 环境变量配置
├── client.py            # OpenAI 兼容 chat 客户端
├── exception.py         # AIException + 元类劫持
├── handler.py           # 决策环 + ai_guard + install_hook
├── context.py           # 调用点指纹 / 日志环
└── patcher.py           # 预处理脚本缓存与沙箱执行
tests/
└── test_pyexcept_ai.py  # 5 个端到端场景(全部用 mock LLM)
```

## 测试

```bash
pytest
```

覆盖:

1. 格式错误恢复(AI 返回 `continue` + 修复值)
2. 循环去重(写出 prehandler 后,后续 9 次迭代不再调 AI)
3. 致命退出(`abort` 时写入 markdown 日志并 re-raise)
4. `except AIException` 兼容性(可以接住 `ValueError` 等任意异常)
5. 调用预算升级(超过 3 次自动放弃 AI,改 raise)

## 安全说明

- AI 生成的预处理脚本默认运行在 **受限命名空间**:仅允许 `_SAFE_BUILTINS` 中列出的 builtins 以及 `json/re/math/datetime/itertools/functools/collections` 等只读模块。
- 想要解锁完整 Python 能力(`os` / `subprocess` / `socket` 等)需主动设置 `PYEXCEPT_AI_ALLOW_UNSAFE=1`,**自负风险**。
- 缓存的预处理脚本是普通 `.py` 文件,提交版本控制前请人工审阅。

## License

MIT

