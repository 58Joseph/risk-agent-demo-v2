"""
FastAPI 服务层 + slowapi限流
将Agent能力封装为RESTful API（支持多轮对话 session_id）
启动: python api.py
访问: http://127.0.0.1:8000/docs (Swagger文档)
"""
import os
import asyncio
import uuid
import json
import traceback
import logging

os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"

from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse, FileResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from pydantic import BaseModel, Field
from typing import Optional, List, Dict
from agent.config import settings
from agent.graph import run_agent, stream_agent

# 初始化限流器
limiter = Limiter(key_func=get_remote_address, default_limits=[settings.rate_limit])

app = FastAPI(
    title="🛡️ 风控数据分析 Agent API",
    description="基于LangGraph构建的风控数据自然语言查询Agent。\n\n"
                "**架构**: FastAPI → LangGraph(8节点) → MySQL\n\n"
                "**能力**: 指代消解 | 意图理解 | 表选择(规则+RAG) | SQL生成 | 数据分析 | 报告生成\n\n"
                "**多轮对话**: 传入同一 session_id 即可连续追问（支持「那风险事件呢？」等指代问题）",
    version="1.1.0",
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


class QueryRequest(BaseModel):
    """请求模型 - Pydantic类型提示驱动自动文档"""
    question: str
    session_id: Optional[str] = Field(
        default=None,
        description="会话ID。同一会话传相同ID可连续多轮追问；不传则服务端自动生成新会话",
    )


class QueryResponse(BaseModel):
    """响应模型"""
    session_id: str = ""
    question: str = ""
    resolved_query: str = ""
    intent: str = ""
    selected_tables: list = []
    sql: str = ""
    data: list = []
    report: str = ""
    chat_history: List[Dict] = []
    error: str = ""


@app.post("/api/agent/query", response_model=QueryResponse)
@limiter.limit(settings.rate_limit)
async def query_agent(request: Request, req: QueryRequest):
    """Agent查询接口（支持多轮对话）

    - 接收自然语言问题 + 可选 session_id
    - 自动完成: 指代消解→意图理解→表选择→SQL生成→执行查询→数据分析→报告生成
    - 同一 session_id 连续调用即可多轮追问，Agent 会记住上下文
    - 返回SQL、数据、分析报告、会话历史
    - 限流保护: {settings.rate_limit}
    """
    try:
        # 在线程池中执行同步 run_agent，避免阻塞 FastAPI 事件循环
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None, run_agent, req.question, req.session_id or None,
        )
        return QueryResponse(
            session_id=result.get("session_id") or "",
            question=req.question,
            resolved_query=result.get("resolved_query") or req.question,
            intent=result.get("intent") or "",
            selected_tables=result.get("selected_tables") or [],
            sql=result.get("sql") or "",
            data=result.get("data") or [],
            report=result.get("report") or "",
            chat_history=result.get("chat_history") or [],
            error=result.get("error") or "",
        )
    except Exception as e:
        logging.getLogger("risk-agent").exception(f"[api] Agent执行错误: {e}")
        return QueryResponse(
            report=f"Agent执行错误: {str(e)}",
            error=str(e),
        )


@app.get("/health")
async def health():
    """健康检查"""
    return {
        "status": "ok",
        "service": "risk-agent-api",
        "rate_limit": settings.rate_limit,
        "max_iterations": settings.max_iterations,
        "multi_turn": True,
        "streaming": True,
    }


@app.get("/api/agent/stream")
async def stream_query(question: str, session_id: Optional[str] = None):
    """Agent流式接口（SSE，节点级进度）

    以 Server-Sent Events 推送执行过程，前端可实时展示"正在做什么"：
    - 每个节点完成时推送一条 `data: {"node": ..., "status": "done", "detail": ...}`
    - 全部完成后推送 `data: {"node": "__final__", "detail": 完整结果}`

    用法: curl -N "http://127.0.0.1:8000/api/agent/stream?question=上月欺诈交易有多少笔"
    """
    async def event_generator():
        try:
            # stream_agent 是同步生成器，在 executor 中迭代避免阻塞事件循环
            loop = asyncio.get_running_loop()
            for ev in await loop.run_in_executor(
                None,
                lambda: list(stream_agent(question, session_id or None)),
            ):
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
            yield "event: done\ndata: {}\n\n"
        except Exception as e:
            logging.getLogger("risk-agent").exception(f"[api] stream 错误: {e}")
            yield f"event: error\ndata: {json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # 禁用代理缓冲，保证实时
        },
    )


# ---- 独立前端页面（web/index.html，ChatGPT 风格多会话聊天 UI）----
WEB_INDEX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "index.html")


@app.get("/", include_in_schema=False)
async def web_index():
    """返回独立前端页面（不干扰 /api/* 与 /docs 路由）"""
    return FileResponse(
        WEB_INDEX,
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


if __name__ == "__main__":
    import uvicorn
    print(f"🚀 启动FastAPI服务: http://{settings.api_host}:{settings.api_port}")
    print(f"📖 Swagger文档: http://{settings.api_host}:{settings.api_port}/docs")
    print(f"🔒 限流: {settings.rate_limit}")
    print(f"💬 多轮对话: 同一 session_id 连续追问")
    print(f"⚡ 流式接口: /api/agent/stream?question=...")
    uvicorn.run(app, host=settings.api_host, port=settings.api_port)
