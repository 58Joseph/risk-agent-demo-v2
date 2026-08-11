"""
MySQL 连接池模块
简单的线程安全连接池，避免每次查询创建新连接
"""
import queue
import logging
import pymysql
from agent.config import settings

logger = logging.getLogger("risk-agent")


class SimpleConnectionPool:
    """基于 queue.Queue 的 MySQL 连接池，支持连接健康检查和自动重建"""

    def __init__(self, min_size=2, max_size=5):
        self.min_size = min_size
        self.max_size = max_size
        self._pool = queue.Queue(maxsize=max_size)
        self._created = 0
        # 预创建最小连接数
        for _ in range(min_size):
            self._create_connection()

    def _create_connection(self):
        """创建新连接并放入池中"""
        conn = pymysql.connect(
            **settings.mysql_config,
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=True,
        )
        self._pool.put(conn)
        self._created += 1
        logger.debug(f"[连接池] 创建新连接 (当前池内: {self._pool.qsize()})")

    def get_connection(self):
        """从池中获取一个连接，必要时创建新连接"""
        try:
            conn = self._pool.get_nowait()
            # 健康检查：ping一下确认连接还活着
            try:
                conn.ping(reconnect=True)
            except Exception:
                logger.debug("[连接池] 连接已断开，重新创建")
                conn = self._create_direct_connection()
            return conn
        except queue.Empty:
            if self._created < self.max_size:
                conn = self._create_direct_connection()
                self._created += 1
                return conn
            else:
                # 池已满，阻塞等待
                logger.debug("[连接池] 池已满，等待可用连接...")
                return self._pool.get()

    def _create_direct_connection(self):
        """直接创建连接（不放入池中）"""
        return pymysql.connect(
            **settings.mysql_config,
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=True,
        )

    def return_connection(self, conn):
        """归还连接到池中"""
        if conn and conn.open:
            try:
                self._pool.put_nowait(conn)
            except queue.Full:
                conn.close()
                logger.debug("[连接池] 池已满，关闭多余连接")
        elif conn:
            try:
                conn.close()
            except Exception:
                pass

    def close_all(self):
        """关闭池中所有连接"""
        while not self._pool.empty():
            try:
                conn = self._pool.get_nowait()
                conn.close()
            except Exception:
                pass
        self._created = 0
        logger.debug("[连接池] 所有连接已关闭")


# 全局连接池单例
_pool_instance = None


def get_pool():
    """获取全局连接池单例"""
    global _pool_instance
    if _pool_instance is None:
        _pool_instance = SimpleConnectionPool(
            min_size=getattr(settings, 'db_pool_min_size', 2),
            max_size=getattr(settings, 'db_pool_max_size', 5),
        )
    return _pool_instance
