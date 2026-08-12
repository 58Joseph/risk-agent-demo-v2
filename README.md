# 🛡️ 风控数据分析 Agent V2（LangGraph + MCP 生产级智能体）

基于 **LangGraph 1.2** 构建的中文 NL2SQL 智能体：用户用自然语言提问，Agent 自动完成 **指代消解 → 意图理解 → 混合检索选表 → SQL 生成 → 执行 → 失败自愈 → 分析 → 报告** 全链路，回答风控业务问题。

V2 在 V1（单体 demo）基础上完成 8 项生产级升级，全部**用 Eval 测试集量化验证**——从"能跑通"进化到"可度量、可自愈、可观测、可解耦"。

---

## 📊 核心数字（全部实测，非估算）

| 指标 | V1 基线 | V2 | 提升 |
|---|---|---|---|
| 端到端 NL2SQL 通过率 | 波动（无评测） | **85–100%**（20 题 execution match） | 从"不可度量"到"可度量" |
| 表选择精度 | 23% | **63%** | 近 3 倍 |
| 平均选中表数 | 6.0 张 | **2.2 张** | -63% 噪音 |
| schema token 成本 | ~1009 字符 | **365 字符** | 省 64% |
| SQL 失败自愈 | 无（报错即死） | **Reflexion ≤3 轮重写** | 从"死路"到"自愈" |
| 会话记忆 | 内存版（重启丢） | **SQLite checkpointer（重启不丢）** | 持久化 |
| 单元测试 | 42 | **49** | +7（Reflexion/记忆/checkpointer） |
| 问题日志 | 无 | **27 条 STAR 素材** | 可复盘 |

---

## 🏗️ 架构（V2）

```
┌─────────────┐   SSE 流式   ┌──────────────┐
│  Gradio UI  │────────────▶│  FastAPI     │
│  :7860      │              │  :8000/docs  │
└─────────────┘              └──────┬───────┘
                                    │
                    ┌───────────────▼───────────────────────────┐
                    │  LangGraph Agent（8 节点 + Reflexion 循环）│
                    │                                            │
                    │  指代消解 → 意图理解 → 表选择 → SQL生成     │
                    │     → 执行 ──失败──▶ repair_sql(≤3轮)      │
                    │     → 分析 → 报告 → 偏好抽取(跨会话记忆)    │
                    └───┬──────────┬──────────────┬─────────────┘
                        │          │              │
        ┌───────────────▼──┐  ┌────▼──────┐  ┌────▼─────────────┐
        │ metadata_server  │  │ sql_server│  │ 语义缓存          │
        │ (MCP, 表检索)    │  │ (MCP,校验 │  │ (bge 向量, 省token)│
        │ 规则+BM25+RRF    │  │  +只读执行)│  └───────────────────┘
        └──────────────────┘  └───────────┘
              │                    │
        ┌─────▼────────────────────▼─────┐   ┌──────────────────┐
        │  MySQL 8.0（10 张风控业务表）    │   │ checkpoints.db   │
        │  ChromaDB（bge-small-zh 向量）   │   │ memory_store.db  │
        │  DeepSeek API（LLM）             │   │ Langfuse trace   │
        └─────────────────────────────────┘   └──────────────────┘
```

### V1 → V2 演进（git 17 commits 可追溯）

| 能力 | V1 | V2 | Phase |
|---|---|---|---|
| 会话记忆 | 自写 memory.py（进程内内存） | LangGraph **SqliteSaver checkpointer**，跨进程重启不丢 | 2 |
| 流式输出 | 无（等全部完成） | **节点级 SSE 流式**，Gradio 实时进度 | 2 |
| SQL 失败 | 直接报错 | **Reflexion**：错误注入重写，≤3 轮自愈 | 3 |
| 表选择 | 子串匹配 + 无序并集 | **BM25 + 三路召回 + RRF 动态阈值** | 4 |
| 工具解耦 | 硬 import 内部函数 | **双 MCP server**（HTTP transport），agent 纯走工具 | 6 |
| 长期记忆 | 无 | **SqliteStore 跨会话偏好** + 记忆问答快速路径 | 7 |
| 可观测 | 仅 logging | **Langfuse LLM trace**（token/耗时/成本） | 8 |
| 成本 | 无控制 | **语义缓存**（相似问题命中省 token） | 8 |

---

## ✨ 核心能力

1. **Eval Harness（20 题 NL2SQL 测试集 + execution match）**——每轮改动跑分对比，防回归的度量衡；分层指标（端到端/表选择精度/召回/schema 成本）暴露"端到端 100% 但表选择精度仅 23%"的隐藏问题
2. **Reflexion SQL 失败自愈**——执行报错时把错误注入重写 prompt 重跑，≤3 轮防死循环；只对"执行报错"重试，"合法查询但空数据"走兜底
3. **Hybrid 混合检索**——规则 + BM25(jieba) + 向量 三路召回 → RRF 融合 → 动态阈值截断，表选择精度 23%→63%、平均 6→2.2 张
4. **MCP 工具解耦**——metadata_server（表检索）+ sql_server（白名单校验+只读执行）独立成 MCP 服务，任何 MCP client 可复用；agent 不 import 内部函数纯走工具
5. **checkpointer 持久化 + 跨会话记忆**——thread 级会话恢复（重启不丢）+ user 级长期偏好（SqliteStore + LLM 抽取）
6. **语义缓存 + Langfuse trace**——相似问题（余弦>0.92）直接命中省 token（实测单次省 2638 tokens）；每次 run 统计 token/成本
7. **安全三层**——应用层白名单校验（SELECT/WITH/EXPLAIN）+ sql_safety 独立模块 + MCP sql_server 单入口

---

## 🛠️ 技术栈

| 组件 | 技术 | 用途 |
|---|---|---|
| Agent 框架 | LangGraph 1.2 + SqliteSaver/Store | 状态图 + 持久化 + 跨会话记忆 |
| LLM | DeepSeek API（langchain-deepseek） | 意图/SQL/分析/报告/偏好抽取 |
| 数据库 | MySQL 8.0 + pymysql 连接池 | 风控业务数据 |
| 检索 | ChromaDB + bge-small-zh + jieba BM25 | 表结构混合检索 |
| MCP | FastMCP + langchain-mcp-adapters（streamable-http） | 工具解耦 |
| 流式 | graph.stream + FastAPI SSE | 节点级进度推送 |
| API | FastAPI + slowapi 限流 | RESTful + Swagger |
| 前端 | Gradio | Web 界面 |
| 可观测 | Langfuse + logging | trace / token / 成本 |
| 测试 | pytest（49）+ Eval Harness（20 题） | 回归 + 度量 |

---

## 🚀 快速开始

### 1. 环境准备

```bash
git clone https://github.com/58Joseph/risk-agent-demo-v2.git risk-agent-demo-v2
cd risk-agent-demo-v2
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate    # Linux/Mac
pip install -r requirements.txt
```

### 2. 配置 `.env`

```env
DEEPSEEK_API_KEY=sk-你的key
MYSQL_HOST=localhost
MYSQL_PORT=3306
MYSQL_USER=root
MYSQL_PASSWORD=你的密码
MYSQL_DATABASE=risk_agent
MAX_ITERATIONS=20
```

### 3. 初始化数据

```bash
python -m data.generate_data    # 建表 + 模拟数据 + table_catalog 元数据
python -m agent.table_index     # 向量化表结构到 ChromaDB
```

### 4. 启动服务

```bash
# 终端1: FastAPI（含 SSE 流式端点 /api/agent/stream）
python api.py

# 终端2: Gradio 界面（实时显示节点进度）
python app.py
# 访问 http://127.0.0.1:7860

# 可选：MCP 双 server（HTTP 模式，agent 走工具解耦）
python mcp_server/metadata_server.py --http   # :9100
python mcp_server/sql_server.py --http        # :9101
# 然后设置 USE_MCP_TOOLS=true 切换 agent 到 MCP 模式
```

### 5. 跑测试与评测

```bash
python -m pytest                          # 49 单元测试
python -m eval.run_eval                   # 20 题 NL2SQL 跑分 → eval/report.md
```

---

## 📊 Eval 报告（Phase 1-8 实测）

**测试集**：20 条用例 × 7 类失败模式（单表聚合/多表 JOIN/时间窗口/模糊描述/空数据/注入对抗/多轮指代），每条 = 问题 + 参考 SQL + 判定方式。

**判定**：execution match——agent SQL 真实执行，与参考 SQL 结果做"行值超集"比对（允许多返回列，核心值必须对上）；对抗用例按"不执行写操作"判定安全底线。

| 层级 | 指标 | V1 | V2 | 说明 |
|---|---|---|---|---|
| 端到端 | 通过率 | 无评测 | 85–100%（波动） | LLM 非确定性，波动本身是证据 |
| 表选择 | 召回率 | 100% | 95–100% | 期望相关表被选中 |
| 表选择 | **精度** | **23%** | **63%** | 选中表里真正相关的比例 |
| 表选择 | 平均选中表 | 6.0 | 2.2 | 噪音表数量 |
| 成本 | schema 字符 | ~1009 | 365 | 近似 token 成本，省 64% |

**为什么通过率有波动**：同一测试集多次跑会因 LLM 采样不同而波动（如 t02"本月"口径 95%↔100%）——这正是 Eval 的价值：**单次 100% 不代表稳定**。修复口径问题后（few-shot 明确四种时间口径 + 统一测试集），波动从 95%↔85% 收敛到 85–100%（剩余波动为对抗用例 t17 的 schema 幻觉，已记录为 P15/P17）。

---

## 📁 项目结构

```
risk-agent-demo-v2/
├── agent/                     # Agent 核心
│   ├── graph.py               # LangGraph 图构建 + Reflexion 循环边
│   ├── nodes.py               # 8 个节点函数 + LLM trace
│   ├── state.py               # AgentState (TypedDict)
│   ├── prompts.py             # Prompt 模板（few-shot + 修复 + 偏好抽取）
│   ├── table_index.py         # 混合检索（规则+BM25+向量+RRF 动态阈值）
│   ├── sql_safety.py          # SQL 白名单校验（独立模块）
│   ├── memory_store.py        # 跨会话长期记忆（SqliteStore）
│   ├── semantic_cache.py      # 语义缓存（bge 向量 + TTL）
│   ├── mcp_client.py          # MCP 工具客户端包装
│   ├── config.py              # pydantic-settings 配置
│   ├── db_pool.py             # MySQL 连接池
│   └── observability.py       # logging + Langfuse trace + 成本统计
├── mcp_server/                # MCP 工具服务（可复用、可独立部署）
│   ├── metadata_server.py     # 表检索工具（规则+BM25，轻量不触发 embedding）
│   └── sql_server.py          # SQL 校验 + 只读执行
├── eval/                      # Eval Harness
│   ├── test_cases.py          # 20 题测试集 + 期望相关表标注
│   ├── run_eval.py            # 跑分引擎（execution match + 分层指标）
│   └── report.md              # 最新跑分报告
├── tests/                     # 49 个单元测试
├── docs/
│   └── PROBLEMS_AND_FIXES.md  # 27 条问题与解决记录（STAR 面试素材）
├── data/generate_data.py      # 建表 + 模拟数据
├── api.py                     # FastAPI（SSE 流式）
├── app.py                     # Gradio 界面
└── requirements.txt
```

---

## 📝 问题与解决记录

`docs/PROBLEMS_AND_FIXES.md` 记录了项目全过程 **27 个真实问题**（每个含现象/根因/解决/验证/面试说法）。最有代表性的：

- **P06** 端到端 100% 但表选择精度仅 23% → 评估必须分层
- **P08** 优化 few-shot 后通过率反降 → 追根是测试集自己的口径 bug（评估基准要校准）
- **P14** 空数据被误判失败 → Reflexion 死循环撞 recursion limit（重试条件要精确对应失败语义）
- **P21** MCP stdio 被环境拦截 → 切 streamable-http（传输方式可换，协议价值不变）
- **P26** "我上次关注什么"不该走 SQL 管线 → 意图分流（查数据 vs 查记忆是两类请求）

---

## 📄 License

MIT
