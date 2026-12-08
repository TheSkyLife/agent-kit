# Python 后端规则包（python-backend）

## 适用范围
Python 后端服务、API、脚本、CLI。

## 环境与依赖
- 用 uv 管理依赖（pyproject.toml + uv.lock）。
- requires-python 明确下限，不写死上限。
- 依赖最小化，能用标准库不用三方库。

## 项目结构
```
src/
  <pkg>/
    __init__.py
    api/         # 接口层
    services/    # 业务层
    models/      # 数据模型
    cli.py       # 命令行入口
tests/
pyproject.toml
```

## 规范
- 类型注解：公开函数、方法必须注解参数与返回值。
- 用 pytest 写测试；测试命名 test_<功能>。
- 配置用环境变量 + pydantic-settings（或 dataclass）。
- 日志用标准 logging，不 print。

## 接口
- REST 用 FastAPI；返回统一响应结构。
- 错误码与 HTTP 状态语义一致。
- 入参校验（pydantic），非法输入 4xx。

## 数据访问
- ORM（SQLAlchemy）或原生 SQL 二选一，保持一致。
- 连接串从环境变量读取，不硬编码。
