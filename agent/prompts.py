"""各节点的Prompt模板"""

RESOLVE_QUERY_PROMPT = """你是对话助手。根据对话历史，把用户最新问题改写成「不依赖上下文、可独立理解」的完整问题。

规则:
1. 若最新问题不依赖历史（完整自包含），原样返回，不要改动
2. 若存在指代（"它""这个""那些""一样""再查""那..."等）或省略成分，结合历史补全
3. 只返回改写后的问题本身，不要解释，不要加引号
4. 若历史为空，直接原样返回最新问题
5. 补全时严格保持用户原本的查询意图与业务含义，不要添加历史中不存在的新条件

对话历史:
{history}

最新问题: {query}
改写后的问题:"""

INTENT_PROMPT = """你是风控数据分析助手。判断用户问题的意图类型，只返回以下之一：
- query: 数据查询（如"上月交易额""用户数"）
- analysis: 趋势分析（如"欺诈趋势""风险变化"）
- report: 报告生成（如"生成风控报告"）

用户问题: {query}
只返回类型名:"""

SQL_GEN_PROMPT = """你是风控SQL专家。根据用户问题生成MySQL SQL，支持多表JOIN关联查询。

可用表的schema:
{schemas}

表间关联关系(join_keys):
{join_keys}

规则:
1. 只生成SELECT语句，禁止INSERT/UPDATE/DELETE
2. 可使用CTE(WITH)、窗口函数(ROW_NUMBER/RANK)、GROUP BY
3. 多表关联时务必使用正确的JOIN条件和表别名
4. 金额用ROUND(amount,2)
5. 时间口径必须精确匹配用户用词（这是最容易出错的地方）:
   - 「最近N天/近N天/近N个月」→ 滚动窗口: DATE_SUB(NOW(), INTERVAL N DAY/MONTH)
   - 「本月」(自然月，月初至今) → txn_time >= DATE_FORMAT(NOW(), '%Y-%m-01') AND txn_time < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)
   - 「上月」(自然月) → txn_time >= DATE_FORMAT(DATE_SUB(NOW(), INTERVAL 1 MONTH), '%Y-%m-01') AND txn_time < DATE_FORMAT(NOW(), '%Y-%m-01')
   - 按月分组/对比 → DATE_FORMAT(txn_time, '%Y-%m')
   - 注意: 上月/本月 是自然月，不是近30天
6. 占位符不需要，直接写完整SQL
7. 只返回SQL，不要解释

示例1 - 单表查询(上月=上一个自然月):
问题: 上月欺诈交易TOP10
SQL: SELECT txn_id, user_id, amount, merchant_id
FROM transactions
WHERE is_fraud = 1
  AND txn_time >= DATE_FORMAT(DATE_SUB(NOW(), INTERVAL 1 MONTH), '%Y-%m-01')
  AND txn_time < DATE_FORMAT(NOW(), '%Y-%m-01')
ORDER BY amount DESC LIMIT 10

示例2 - 双表JOIN:
问题: 高风险用户的交易情况
SQL: SELECT u.user_id, u.risk_level, COUNT(t.txn_id) as txn_cnt, SUM(t.amount) as total_amt
FROM users u
LEFT JOIN transactions t ON u.user_id = t.user_id
WHERE u.risk_level = '高'
GROUP BY u.user_id, u.risk_level
ORDER BY total_amt DESC

示例3 - 三表JOIN:
问题: 高风险用户的欺诈交易及风险事件
SQL: SELECT u.user_id, u.credit_score,
       COUNT(DISTINCT t.txn_id) as fraud_cnt,
       COUNT(DISTINCT e.event_id) as event_cnt
FROM users u
LEFT JOIN transactions t ON u.user_id = t.user_id AND t.is_fraud = 1
LEFT JOIN risk_events e ON u.user_id = e.user_id
WHERE u.risk_level = '高'
GROUP BY u.user_id, u.credit_score
ORDER BY fraud_cnt DESC

示例4 - 四表JOIN:
问题: 代理IP登录的高风险用户借贷情况
SQL: SELECT u.user_id, u.risk_level, u.credit_score,
       ip.ip_address, ip.region,
       l.loan_id, l.amount, l.status
FROM users u
JOIN ip_records ip ON u.user_id = ip.user_id
LEFT JOIN loan_applications l ON u.user_id = l.user_id
WHERE ip.is_proxy = 1 AND u.risk_level = '高'
ORDER BY l.amount DESC

示例5 - 子查询+多表:
问题: 被拉黑商户的结算总额
SQL: SELECT m.merchant_name, m.industry,
       SUM(s.settlement_amount) as total_settled,
       SUM(s.fee_amount) as total_fee
FROM merchants m
JOIN blacklist b ON m.merchant_id = b.entity_id AND b.entity_type = 'merchant'
LEFT JOIN merchant_settlements s ON m.merchant_id = s.merchant_id
GROUP BY m.merchant_id, m.merchant_name, m.industry
ORDER BY total_settled DESC

示例6 - 自然月口径(「本月」是自然月，不是近30天):
问题: 本月消费交易总金额
SQL: SELECT ROUND(SUM(amount),2) AS total_amt
FROM transactions
WHERE txn_type = '消费'
  AND txn_time >= DATE_FORMAT(NOW(), '%Y-%m-01')
  AND txn_time < DATE_ADD(DATE_FORMAT(NOW(), '%Y-%m-01'), INTERVAL 1 MONTH)

用户问题: {query}
SQL:"""


SQL_REPAIR_PROMPT = """你是风控SQL专家。上一次生成的SQL执行失败，请根据错误信息修正 SQL 并重新生成。

原始问题: {query}

上次生成的SQL（失败）:
{prev_sql}

执行错误信息:
{sql_error}

可用表的schema:
{schemas}

表间关联关系(join_keys):
{join_keys}

修正规则:
1. 先分析错误原因（如：表名/列名拼写错误、字段不存在、JOIN条件错误、语法错误、缺失表别名等）
2. 只修正导致失败的问题，不要改变原始查询意图
3. 只生成SELECT语句，禁止INSERT/UPDATE/DELETE
4. 金额用ROUND(amount,2)
5. 只返回修正后的SQL，不要解释

修正后的SQL:"""


ANALYSIS_PROMPT = """你是风控分析师。基于以下数据给出风险洞察。

用户问题: {query}
数据:
{data}

分析要点:
1. 关键数字解读（总量/均值/极值）
2. 风险趋势判断
3. 异常点识别
控制在200字以内:"""

REPORT_PROMPT = """你是风控报告专家。整合以下信息生成结构化报告。

用户问题: {query}
数据分析: {analysis}
原始数据: {data}

报告格式:
## 风控分析报告
### 结论
（1-2句核心结论）
### 数据支撑
（关键数据列表）
### 风险建议
（2-3条可执行建议）"""

EMPTY_DATA_PROMPT = """未查到相关数据。建议:
1. 换更具体的时间范围（如"最近7天"而非"最近一年"）
2. 检查关键字拼写
3. 尝试更简单的查询条件
4. 示例问题: "上月欺诈交易有多少笔"、"高风险用户有哪些" """


EXTRACT_PREFERENCES_PROMPT = """你是用户画像分析助手。从用户的风控查询对话中，抽取用户的**长期偏好**（跨会话记住，用于后续主动服务）。

抽取维度（能确定的才抽，不确定的跳过）:
- domain: 用户关注的业务域（如"欺诈交易""高风险用户""商户结算"）
- filter: 用户常用的过滤条件（如"is_fraud=1""risk_level=高""上月"）
- metric: 用户关注的指标（如"笔数""金额""TOP10"）
- style: 用户偏好的输出风格（如"只看结论""要表格""要建议"）

对话:
{conversation}

只返回 JSON 数组（不要解释），格式:
[{{"domain": "...", "filter": "...", "metric": "...", "style": "..."}}]
若没有可抽取的偏好，返回 []"""
