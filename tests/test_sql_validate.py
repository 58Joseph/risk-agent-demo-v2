"""SQL 安全校验单元测试"""
import pytest
from agent.nodes import _validate_sql


class TestSQLValidation:
    """测试 SQL 安全校验函数"""

    def test_simple_select_allowed(self):
        valid, reason = _validate_sql("SELECT * FROM users")
        assert valid
        assert reason == "OK"

    def test_select_with_where_allowed(self):
        valid, reason = _validate_sql(
            "SELECT user_id, amount FROM transactions WHERE is_fraud = 1"
        )
        assert valid

    def test_cte_allowed(self):
        valid, reason = _validate_sql(
            "WITH fraud_users AS (SELECT user_id FROM transactions WHERE is_fraud=1) "
            "SELECT * FROM fraud_users"
        )
        assert valid

    def test_explain_allowed(self):
        valid, reason = _validate_sql("EXPLAIN SELECT * FROM users")
        assert valid

    def test_insert_blocked(self):
        valid, reason = _validate_sql("INSERT INTO users VALUES (1, 'test')")
        assert not valid
        assert "INSERT" in reason

    def test_update_blocked(self):
        valid, reason = _validate_sql("UPDATE users SET name = 'hacker'")
        assert not valid
        assert "UPDATE" in reason

    def test_delete_blocked(self):
        valid, reason = _validate_sql("DELETE FROM users WHERE user_id = 'U001'")
        assert not valid
        assert "DELETE" in reason

    def test_drop_blocked(self):
        valid, reason = _validate_sql("DROP TABLE users")
        assert not valid
        assert "DROP" in reason

    def test_alter_blocked(self):
        valid, reason = _validate_sql("ALTER TABLE users ADD COLUMN test INT")
        assert not valid

    def test_truncate_blocked(self):
        valid, reason = _validate_sql("TRUNCATE TABLE users")
        assert not valid

    def test_sql_with_comment_checked(self):
        """注释行不应绕过安全检查"""
        valid, reason = _validate_sql(
            "-- SELECT\nDROP TABLE users"
        )
        assert not valid

    def test_column_named_update_not_blocked(self):
        """列名包含 'update' 不应被误判（因为必须完整匹配单词边界）"""
        valid, reason = _validate_sql(
            "SELECT update_time, user_id FROM users"
        )
        assert valid

    def test_empty_sql_blocked(self):
        valid, reason = _validate_sql("")
        assert not valid
