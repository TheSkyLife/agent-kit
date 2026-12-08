"""黄金样本：符合 python-backend 规则的 FastAPI 接口示例。"""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="example", version="0.1.0")


class GreetRequest(BaseModel):
    name: str


class ApiResponse(BaseModel):
    code: int
    data: Any
    message: str = "ok"


@app.post("/greet")
def greet(req: GreetRequest) -> ApiResponse:
    """统一响应结构 + pydantic 入参校验 + 类型注解的示例。"""
    return ApiResponse(code=0, data={"hello": req.name})
