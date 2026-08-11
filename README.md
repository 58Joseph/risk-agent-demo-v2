# 🛡️ 风控数据分析 Agent

基于 LangGraph 构建的风控数据自然语言查询 Agent。用户用自然语言提问，Agent 自动完成：意图理解 → 表选择(RAG) → SQL 生成 → MySQL 查询 → 数据分析 → 报告生成。

## 🏗️ 架构

```
┌─────────────┐     ┌──────────────┐     ┌───────────────────────────────────┐
│  Gradio UI  │────▶│  FastAPI     │────▶│  LangGraph Agent (7节点状态图)    │
│  :7860      │HTTP│  :8000/docs  │     │                                   │
└─────────────┘     └──────────────┘     │  意图理解 → 表选择(规则+RAG)      │
                                         │    → SQL生成 → MySQL查询          │
                                         │    → 数据分析 → 报告生成          │
                                         │    (条件边: 空数据处理)           │
                                         └───────────┬─────────────────────┘
                                                     │
                                          ┌──────────┴──────────┐
                                          │  MySQL 8.0          │
                                          │  ChromaDB (RAG)     │
                                          │  DeepSeek API (LLM) │
                                          └─────────────────────┘
```

## ✨ 核心亮点

1. **LangGraph 状态图** - 7 节点工作流 + 2 条件边，非简单 AgentExecutor
2. **规则+RAG+关联扩展 三层表选择** - 解决真实场景百表千表的检索问题（规则层保准确 + RAG 层处理长尾 + join_keys 自动带出可关联表，支持多表 JOIN 场景）
3. **复杂 SQL 生成** - LLM 生成含 CTE/窗口函数/多表 JOIN 的 MySQL 查询（5 个 Few-Shot 示例覆盖 1-4 表 JOIN）
4. **10 张风控业务表** - 覆盖交易/用户/风险事件/商户/设备/IP/黑名单/信贷/稽核/结算 10 个业务域，表间通过 user_id/merchant_id 关联
5. **FastAPI 服务化** - Pydantic 类型驱动 + Swagger 自动文档 + Agent 能力接口化
6. **工程化增强** - tenacity 容错重试 + slowapi 限流 + pydantic-settings 配置 + recursion_limit 防死循环
7. **可观测性** - Python logging 全链路日志 + Langfuse 支持（可选）
8. **Docker 部署** - docker-compose 一键启动 MySQL + API + 界面

## 🛠️ 技术栈

| 组件 | 技术 | 用途 |
|---|---|---|
| Agent 框架 | LangGraph | 7节点状态图 + 条件边 |
| LLM | DeepSeek API | 意图理解/SQL生成/分析/报告 |
| 数据库 | MySQL 8.0 + pymysql | 风控业务数据存储 |
| 向量检索 | ChromaDB + bge-small-zh | 表结构 RAG 语义检索 |
| API 服务 | FastAPI + Pydantic | RESTful API + Swagger |
| 前端 | Gradio + httpx | Web 界面 + 异步调用 |
| 容错 | tenacity | LLM 调用 3 次重试 |
| 限流 | slowapi | API 速率限制 |
| 配置 | pydantic-settings | 环境变量驱动 |
| 可观测 | logging + Langfuse | 节点日志 + 全链路追踪 |
| 部署 | Docker + docker-compose | 一键容器化部署 |
| 测试 | pytest + pytest-cov | 单元测试 + 覆盖率 |

## 🚀 快速开始

### 1. 环境准备

```bash
# 克隆项目
cd risk-agent-demo

# 创建虚拟环境
python -m venv .venv
.venv\Scripts\activate  # Windows
# source .venv/bin/activate  # Linux/Mac

# 安装依赖
pip install -r requirements.txt
```

### 2. 配置

编辑 `.env` 文件：

```env
DEEPSEEK_API_KEY=sk-你的key
MYSQL_HOST=localhost
MYSQL_PORT=3306
MYSQL_USER=root
MYSQL_PASSWORD=你的密码
MYSQL_DATABASE=risk_agent
```

### 3. 初始化数据

```bash
# 创建MySQL表 + 生成模拟风控数据
python -m data.generate_data

# 向量化表结构到ChromaDB
python -m agent.table_index
```

### 4. 启动服务

```bash
# 终端1: 启动FastAPI服务
python api.py
# 访问 http://127.0.0.1:8000/docs (Swagger文档)

# 终端2: 启动Gradio界面
python app.py
# 访问 http://127.0.0.1:7860
```

### 5. Docker 部署（可选）

```bash
docker-compose up -d
# MySQL + API + 界面 一键启动
```

## 💡 示例问题

| 问题 | Agent 行为 |
|---|---|
| 上月欺诈交易TOP10商户 | 意图:query → 表:transactions → CTE+GROUP BY → 报告 |
| 高风险用户有哪些特征 | 意图:analysis → 表:users+risk_events → JOIN+聚合 → 特征报告 |
| 本月风险事件统计 | 意图:query → 表:risk_events → COUNT+GROUP BY → 统计报告 |
| 信用分低于600的用户交易情况 | 意图:query → 表:users+transactions → JOIN+WHERE → 分析报告 |

## 📁 项目结构

```
risk-agent-demo/
├── agent/
│   ├── config.py            # pydantic-settings 配置管理
│   ├── state.py             # LangGraph State 定义 (TypedDict)
│   ├── nodes.py             # 7个节点函数 (含tenacity重试+日志)
│   ├── graph.py             # LangGraph StateGraph 构建
│   ├── prompts.py           # 各节点 Prompt 模板
│   ├── table_index.py       # 三层表检索 (规则+RAG+join_keys关联扩展)
│   └── observability.py     # logging + Langfuse 可观测性
├── data/
│   └── generate_data.py     # 10张风控表建表 + Faker模拟数据 + table_catalog元数据
├── tests/
│   └── test_deepseek.py     # API 连接测试
├── api.py                   # FastAPI 服务层 (Swagger+限流)
├── app.py                   # Gradio Web 界面
├── Dockerfile               # 容器化
├── docker-compose.yml       # MySQL+API+界面 一键部署
├── pytest.ini               # 测试配置
├── .coveragerc              # 覆盖率配置
├── requirements.txt         # 依赖
└── .env                     # 环境变量
```

## 📊 Agent 工作流

```
用户问题
  │
  ▼
[1. 意图理解] ── DeepSeek判断: query/analysis/report
  │
  ▼
[2. 表选择] ── 规则匹配(table_catalog) + RAG检索(ChromaDB) 混合
  │
  ▼
[3. SQL生成] ── DeepSeek生成MySQL SQL (CTE/窗口函数/JOIN)
  │
  ▼
[4. 执行查询] ── MySQL执行，返回数据 (含错误兜底)
  │
  ├─ 数据为空 ──▶ [7. 空数据处理] ──▶ END
  │
  ▼
[5. 数据分析] ── DeepSeek分析风险洞察
  │
  ▼
[6. 报告生成] ── DeepSeek生成结构化风控报告
  │
  ▼
  END
```

## 🔧 工程化特性

- **容错**: tenacity 3次重试 + SQL执行错误兜底 + recursion_limit 防死循环
- **限流**: slowapi 10次/分钟 API 保护
- **配置**: pydantic-settings 环境变量驱动，区分 dev/prod
- **可观测**: 每个节点记录开始/结束/耗时到 agent.log，支持 Langfuse 全链路追踪
- **部署**: Docker + docker-compose 一键启动 MySQL + API + 界面

## 📝 License

MIT
