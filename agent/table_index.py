"""
表结构 RAG 检索模块
从MySQL读取表schema，向量化到ChromaDB，实现规则+RAG混合检索
"""
import os
import re
import sys

# 设置HuggingFace国内镜像（必须在import chromadb之前设置）
os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"

import pymysql
import chromadb
from chromadb.utils import embedding_functions

from agent.config import settings
from agent.db_pool import get_pool
from agent.observability import logger

CHROMA_PATH = settings.chroma_path
if not os.path.isabs(CHROMA_PATH):
    CHROMA_PATH = os.path.join(os.path.dirname(__file__), "..", CHROMA_PATH)


def get_mysql_connection():
    """从连接池获取MySQL连接（复用 Settings 统一配置）"""
    return get_pool().get_connection()


def get_all_table_schemas():
    """从 table_catalog 读取所有表的 schema（含join_keys）"""
    conn = get_mysql_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT table_name, business_domain, columns_desc, usage_example, keywords, join_keys "
        "FROM table_catalog"
    )
    rows = cursor.fetchall()
    get_pool().return_connection(conn)
    return [
        {
            "table_name": r["table_name"],
            "business_domain": r["business_domain"],
            "columns_desc": r["columns_desc"],
            "usage_example": r["usage_example"],
            "keywords": r["keywords"],
            "join_keys": r["join_keys"] or "",
        }
        for r in rows
    ]


# ---- ChromaDB 单例（懒加载，避免每次查询都重新加载 client 和 embedding 模型） ----
_chroma_client = None
_embedding_function = None


def _get_chroma_client():
    """获取 ChromaDB PersistentClient 单例"""
    global _chroma_client
    if _chroma_client is None:
        _chroma_client = chromadb.PersistentClient(path=CHROMA_PATH)
    return _chroma_client


def _get_embedding_function():
    """获取 bge-small-zh Embedding 函数单例（模型加载较重，复用）

    优先使用本地 HuggingFace 缓存路径加载模型，完全离线，
    避免 huggingface_hub 联网检查 huggingface.co 导致国内网络超时卡死。
    """
    global _embedding_function
    if _embedding_function is None:
        local_path = _find_local_model_path()
        if local_path:
            logger.info(f"[embedding] 使用本地缓存模型: {local_path}")
            _embedding_function = embedding_functions.SentenceTransformerEmbeddingFunction(
                model_name=local_path
            )
        else:
            # 本地无缓存，回退在线加载（走 hf-mirror 镜像）
            os.environ["HF_HUB_OFFLINE"] = ""
            _embedding_function = embedding_functions.SentenceTransformerEmbeddingFunction(
                model_name="BAAI/bge-small-zh"
            )
    return _embedding_function


def _find_local_model_path() -> str | None:
    """在本地 HuggingFace 缓存中查找 bge-small-zh 模型快照路径（不联网）

    要求快照同时包含有效的 config.json（含 model_type/architectures）和权重文件，
    避免选中下载中断产生的不完整快照目录。
    """
    try:
        from huggingface_hub import scan_cache_dir

        info = scan_cache_dir()
        for repo in info.repos:
            if repo.repo_id == "BAAI/bge-small-zh" and repo.repo_type == "model":
                revisions = sorted(repo.revisions, key=lambda r: r.last_modified, reverse=True)
                for rev in revisions:
                    snap = rev.snapshot_path
                    config_path = os.path.join(snap, "config.json")
                    has_weights = os.path.isfile(os.path.join(snap, "pytorch_model.bin")) or \
                        os.path.isfile(os.path.join(snap, "model.safetensors"))
                    if not (os.path.isfile(config_path) and has_weights):
                        continue
                    # 校验 config.json 是有效模型配置（含 model_type 或 architectures）
                    try:
                        import json
                        with open(config_path, encoding="utf-8") as f:
                            cfg = json.load(f)
                        if "model_type" in cfg or "architectures" in cfg:
                            return str(snap)
                    except Exception:
                        continue
    except Exception as e:
        logger.warning(f"[embedding] 查找本地模型缓存失败: {e}")
    return None


def init_chroma():
    """初始化 ChromaDB 并存储表结构向量（使用bge-small-zh中文Embedding）"""
    client = _get_chroma_client()

    # 删除旧集合（如存在）
    try:
        client.delete_collection("table_schemas")
    except Exception:
        pass

    ef = _get_embedding_function()
    collection = client.create_collection(
        name="table_schemas",
        embedding_function=ef,
        metadata={"description": "风控表结构语义检索"},
    )

    schemas = get_all_table_schemas()
    for i, s in enumerate(schemas):
        # 把表的所有信息拼接成文档用于向量化（含join_keys）
        doc = (
            f"表名:{s['table_name']} 业务域:{s['business_domain']} "
            f"字段:{s['columns_desc']} 用途:{s['usage_example']} "
            f"关键词:{s['keywords']} 关联关系:{s['join_keys']}"
        )
        collection.add(
            documents=[doc],
            metadatas=[{"table_name": s["table_name"]}],
            ids=[f"table_{i}"],
        )

    print(f"✅ 已向量化 {len(schemas)} 张表到 ChromaDB (bge-small-zh)")
    return client


def rag_search_tables(query, top_k=4):
    """RAG 向量检索相关表（复用 ChromaDB 单例和 Embedding 模型）"""
    client = _get_chroma_client()
    ef = _get_embedding_function()
    collection = client.get_collection("table_schemas", embedding_function=ef)
    results = collection.query(query_texts=[query], n_results=top_k)
    table_names = [m["table_name"] for m in results["metadatas"][0]]
    return table_names


def rule_search_tables(query):
    """规则匹配层：基于关键词匹配表"""
    conn = get_mysql_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT table_name, keywords FROM table_catalog")
    rows = cursor.fetchall()
    get_pool().return_connection(conn)

    matched = []
    query_lower = query.lower()
    for row in rows:
        table_name = row["table_name"]
        keywords = row["keywords"]
        keyword_list = [k.strip() for k in keywords.split(",")]
        for kw in keyword_list:
            if kw in query_lower:
                matched.append(table_name)
                break
    return matched


def expand_by_join_keys(selected_tables, max_expand=3):
    """表关系自动扩展：根据join_keys把选中表可关联的表也带进来

    例: 选中 transactions -> 根据 join_keys 自动带出 users 和 merchants
    max_expand: 最多额外扩展的表数，避免无限膨胀
    """
    if not selected_tables:
        return []

    conn = get_mysql_connection()
    cursor = conn.cursor()
    placeholders = ",".join(["%s"] * len(selected_tables))
    cursor.execute(
        f"SELECT table_name, join_keys FROM table_catalog "
        f"WHERE table_name IN ({placeholders})",
        selected_tables,
    )
    rows = cursor.fetchall()
    get_pool().return_connection(conn)

    # 解析join_keys，提取关联的表名
    # join_keys格式: "user_id -> users.user_id, merchant_id -> merchants.merchant_id"
    # 或 "user_id <- transactions.user_id"（被引用）
    related = set()
    for row in rows:
        join_keys = row["join_keys"] or ""
        # 提取所有形如 "table.column" 的引用
        refs = re.findall(r'(\w+)\.(\w+)', join_keys)
        for tbl, _ in refs:
            if tbl not in selected_tables and tbl != row["table_name"]:
                related.add(tbl)

    # 限制扩展数量
    return list(related)[:max_expand]


def select_tables(query, top_k=4):
    """混合检索：规则 + RAG + 表关系扩展，返回表名/schema/join_keys"""
    rule_tables = rule_search_tables(query)
    rag_tables = rag_search_tables(query, top_k)

    # 合并去重，规则层优先
    base_tables = list(dict.fromkeys(rule_tables + rag_tables))

    if not base_tables:
        # 兜底：返回所有表
        base_tables = [s["table_name"] for s in get_all_table_schemas()]

    # 表关系自动扩展：根据选中表的join_keys带出可关联的表
    # max_expand=2，避免选中表过多导致Prompt膨胀、SQL生成质量下降
    expanded = expand_by_join_keys(base_tables, max_expand=2)
    all_tables = list(dict.fromkeys(base_tables + expanded))

    # 获取选中表的完整schema + join_keys
    conn = get_mysql_connection()
    cursor = conn.cursor()
    placeholders = ",".join(["%s"] * len(all_tables))
    cursor.execute(
        f"SELECT table_name, columns_desc, join_keys FROM table_catalog "
        f"WHERE table_name IN ({placeholders})",
        all_tables,
    )
    rows = cursor.fetchall()
    get_pool().return_connection(conn)

    schemas = {r["table_name"]: r["columns_desc"] for r in rows}
    join_keys_map = {r["table_name"]: (r["join_keys"] or "") for r in rows}
    print(f"📋 表选择结果: {all_tables} (规则:{rule_tables} + RAG:{rag_tables} + 关联扩展:{expanded})")
    return all_tables, schemas, join_keys_map


if __name__ == "__main__":
    # 测试混合检索
    print("=== 初始化ChromaDB ===")
    init_chroma()

    print("\n=== 测试混合检索 + 表关系扩展 ===")
    test_questions = [
        "上月欺诈交易TOP10商户",
        "高风险用户有哪些特征",
        "本月风险事件统计",
        "信用分低于600的用户交易情况",
        "代理IP登录的用户借贷情况",
        "被拉黑的商户结算金额",
        "root设备的用户欺诈交易分析",
    ]
    for q in test_questions:
        print(f"\n问题: {q}")
        tables, schemas, join_keys = select_tables(q)
        print(f"选中表: {tables}")
        print(f"关联关系: {join_keys}")
