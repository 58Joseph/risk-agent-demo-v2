"""
Gradio Web界面（多轮对话）
通过FastAPI调用Agent，支持会话历史与连续追问
启动: python app.py
访问: http://127.0.0.1:7860
"""
import os
import asyncio
import gradio as gr
import httpx

# FastAPI服务地址
API_URL = os.getenv("API_URL", "http://127.0.0.1:8000/api/agent/query")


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
    """Gradio 回调：追加消息 -> 调用API -> 更新历史"""
    # 当前问题的回显（用户消息立即上屏）
    history = history + [(message, None)]
    yield "", history, session_state

    try:
        new_sid, result = asyncio.run(chat_agent(message, session_state))
        answer = format_answer(result)
    except Exception as e:
        answer = f"❌ {str(e)}"
        new_sid = session_state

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

基于 LangGraph + FastAPI 构建的风控数据查询 Agent，**支持多轮对话**。

**架构**: Gradio → FastAPI → LangGraph(8节点状态图) → MySQL

**能力**: 指代消解 | 意图理解 | 表选择(规则+RAG) | SQL生成 | 数据分析 | 报告生成

💡 **连续追问示例**: 先问「上月欺诈交易有多少笔」，再问「那风险事件呢？」，Agent 会结合上下文回答。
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
    demo.launch(server_name=host, server_port=port, share=False, theme=gr.themes.Soft())
