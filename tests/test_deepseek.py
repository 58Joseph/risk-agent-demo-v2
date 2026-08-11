"""DeepSeek API 连通性测试"""
import os
import pytest
from dotenv import load_dotenv

load_dotenv()


def test_api_key_configured():
    """验证 API Key 已正确配置"""
    api_key = os.getenv("DEEPSEEK_API_KEY", "")
    assert api_key, "DEEPSEEK_API_KEY 未配置"
    assert "在这里填入" not in api_key, "DEEPSEEK_API_KEY 还是默认占位值"


@pytest.mark.skipif(
    not os.getenv("DEEPSEEK_API_KEY"),
    reason="未配置 DEEPSEEK_API_KEY，跳过 API 调用测试"
)
def test_deepseek_api_call():
    """验证 DeepSeek API 调用成功"""
    from langchain_deepseek import ChatDeepSeek
    api_key = os.getenv("DEEPSEEK_API_KEY", "")

    llm = ChatDeepSeek(model="deepseek-chat", api_key=api_key, temperature=0)
    response = llm.invoke("请只回复两个字：你好")
    assert "你好" in response.content, f"API 响应异常: {response.content}"
