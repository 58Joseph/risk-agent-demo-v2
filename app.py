"""
Gradio Web界面（多轮对话 + 流式）
通过FastAPI调用Agent，支持会话历史、连续追问与节点级流式展示
启动: python app.py
访问: http://127.0.0.1:7860
"""
import os
import asyncio
import json
import gradio as gr
import httpx

# FastAPI服务地址
API_URL = os.getenv("API_URL", "http://127.0.0.1:8000/api/agent/query")
STREAM_URL = os.getenv("STREAM_URL", "http://127.0.0.1:8000/api/agent/stream")


async def chat_agent(question, session_id):
    """通过FastAPI调用Agent（多轮）"""
    try:
        async with httpx.AsyncClient(timeout=180) as client:
            payload = {"question": question}
            if session_id:
                payload["session_id"] = session_id
            response = await client.post(API_URL, json=payload)
            response.raise_for_status()
            result = response.json()

        # 检查JSON层面的错误
        if result.get("error"):
            raise RuntimeError(result["error"])

        new_session_id = result.get("session_id") or session_id
        return new_session_id, result

    except httpx.ConnectError:
        raise RuntimeError("无法连接到后端API服务，请确认 FastAPI 服务已启动 (http://127.0.0.1:8000)")
    except httpx.TimeoutException:
        raise RuntimeError("请求超时，请稍后重试（复杂查询可能需要更长时间）")
    except httpx.HTTPStatusError as e:
        raise RuntimeError(f"API 返回错误 (状态码 {e.response.status_code})，请检查后端日志")
    except Exception as e:
        raise RuntimeError(str(e))


async def chat_agent_stream(question, session_id):
    """通过SSE流式调用Agent，逐节点产出进度

    yield: (进度文本, 最终结果dict 或 None)
    """
    params = {"question": question}
    if session_id:
        params["session_id"] = session_id

    try:
        async with httpx.AsyncClient(timeout=180) as client:
            async with client.stream("GET", STREAM_URL, params=params) as response:
                response.raise_for_status()
                final_result = None
                progress_lines = []
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str:
                        continue
                    try:
                        ev = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    if ev.get("node") == "__final__":
                        final_result = ev.get("detail") or {}
                    elif ev.get("node") == "error":
                        raise RuntimeError(ev.get("detail") or "未知错误")
                    else:
                        node = ev.get("node", "")
                        detail = ev.get("detail", "")
                        label = {
                            "resolve_query": "指代消解",
                            "understand_intent": "意图理解",
                            "select_tables": "表选择",
                            "generate_sql": "SQL 生成",
                            "execute_query": "执行查询",
                            "analyze_data": "数据分析",
                            "generate_report": "报告生成",
                            "handle_empty": "空数据处理",
                        }.get(node, node)
                        progress_lines.append(f"✅ **{label}**: {detail}")
                        yield "\n".join(progress_lines), None

                if final_result is None:
                    final_result = {}
                yield "\n".join(progress_lines), final_result

    except httpx.ConnectError:
        raise RuntimeError("无法连接到后端API服务，请确认 FastAPI 服务已启动 (http://127.0.0.1:8000)")
    except httpx.TimeoutException:
        raise RuntimeError("请求超时，请稍后重试（复杂查询可能需要更长时间）")
    except httpx.HTTPStatusError as e:
        raise RuntimeError(f"API 返回错误 (状态码 {e.response.status_code})，请检查后端日志")
    except Exception as e:
        raise RuntimeError(str(e))


def format_answer(result) -> str:
    """把 Agent 结果格式化为展示文本"""
    report = result.get("report", "无结果")
    sql = result.get("sql", "")
    data = result.get("data", [])
    intent = result.get("intent", "")
    tables = result.get("selected_tables", [])
    resolved = result.get("resolved_query", "")

    output = f"### 📋 查询信息\n\n"
    output += f"- **意图分类**: {intent}\n"
    output += f"- **选中表**: {', '.join(tables)}\n"
    if resolved and resolved != result.get("question", ""):
        output += f"- **消解后问题**: {resolved}\n"
    output += f"\n### 💻 SQL\n\n```sql\n{sql}\n```\n\n"
    output += f"### 📊 数据（前5行）\n\n"
    if data:
        for i, row in enumerate(data[:5]):
            output += f"{i+1}. {row}\n"
    else:
        output += "无数据\n"
    output += f"\n### 📝 分析报告\n\n{report}"
    return output


def respond(message, history, session_state):
    """Gradio 回调：追加消息 -> 流式调用API -> 逐步更新进度 -> 展示最终结果"""
    # 当前问题的回显（用户消息立即上屏）
    history = history + [(message, None)]
    yield "", history, session_state

    progress = ""
    final_result = None
    new_sid = session_state
    try:
        async def run():
            nonlocal new_sid, final_result, progress
            async for p, result in chat_agent_stream(message, session_state):
                progress = p
                if result is not None:
                    final_result = result
                yield p, result
        # 手动驱动异步生成器
        agen = run()
        while True:
            try:
                p, result = asyncio.get_event_loop().run_until_complete(agen.__anext__())
                progress = p
                if result is not None:
                    final_result = result
                # 进度阶段：显示"正在处理..." + 进度
                history = history[:-1] + [(message, f"⏳ 处理中...\n\n{progress}")]
                yield "", history, new_sid
            except StopAsyncIteration:
                break
    except Exception as e:
        progress = f"❌ {str(e)}"
        new_sid = session_state

    # 最终结果
    if final_result is not None:
        if final_result.get("error"):
            answer = f"❌ {final_result['error']}"
        else:
            answer = format_answer(final_result)
        new_sid = final_result.get("session_id") or new_sid
    else:
        answer = progress if progress else "❌ 无结果"

    history = history[:-1] + [(message, answer)]
    yield "", history, new_sid


# 预设示例问题
examples = [
    "上月欺诈交易TOP10商户",
    "高风险用户有哪些特征",
    "本月风险事件统计",
    "信用分低于600的用户交易情况",
    "哪种交易类型的欺诈率最高",
]

with gr.Blocks(title="🛡️ 风控数据分析 Agent", theme=gr.themes.Soft()) as demo:
    gr.Markdown(
        """# 🛡️ 风控数据分析 Agent

基于 LangGraph + FastAPI 构建的风控数据查询 Agent，**支持多轮对话与流式输出**。

**架构**: Gradio → FastAPI(SSE) → LangGraph(8节点状态图 + checkpointer) → MySQL

**能力**: 指代消解 | 意图理解 | 表选择(规则+RAG) | SQL生成 | 数据分析 | 报告生成

💡 **连续追问示例**: 先问「上月欺诈交易有多少笔」，再问「那风险事件呢？」，Agent 会结合上下文回答。
⚡ **流式展示**: 发送问题后，界面会实时显示 Agent 每一步在做什么。
"""
    )

    session_state = gr.State(value=None)  # 会话ID（页面内保持，刷新后重置）

    chatbot = gr.Chatbot(
        label="对话",
        height=480,
        show_label=False,
        avatar_images=(None, None),
        elem_id="chatbot",
    )
    msg = gr.Textbox(
        placeholder="用自然语言问风控数据问题，如：上月欺诈交易有多少笔",
        label="你的问题",
        lines=2,
        show_label=False,
    )
    clear = gr.ClearButton([msg, chatbot], value="🧹 清空对话")

    msg.submit(respond, [msg, chatbot, session_state], [msg, chatbot, session_state])

    gr.Examples(examples=examples, inputs=msg, label="示例问题（点击填充）")

if __name__ == "__main__":
    host = os.getenv("GRADIO_HOST", "0.0.0.0")
    port = int(os.getenv("GRADIO_PORT", "7860"))
    print(f"🚀 启动Gradio界面: http://{host}:{port}")
    print(f"📖 确保FastAPI服务已启动: http://127.0.0.1:8000/docs")
    print(f"💬 多轮对话: 页面内连续追问即可")
    print(f"⚡ 流式: 发送问题后实时显示节点进度")
    demo.launch(server_name=host, server_port=port, share=False, theme=gr.themes.Soft())
