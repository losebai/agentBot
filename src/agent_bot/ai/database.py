"""复用现有连接所有者执行有界事务，并统一内部列名的跨后端引用。"""

from collections.abc import Callable, Iterable
from contextlib import closing, suppress
from typing import Any, TypeVar

import pymysql

from agent_bot.ai.errors import AiError
from agent_bot.database_pool import finish_database_write
from agent_bot.services.chat_timing import chat_stage
from agent_bot.settings import DatabaseParams

T = TypeVar("T")


class AiDatabase:
    """同步数据库事务仅在工作线程执行，日志区分连接和业务回调等待。"""

    def __init__(self, database: DatabaseParams, *, connect: Callable[..., Any]):
        """保留运行时拥有的连接工厂，不在初始化时执行 I/O。"""
        self.params = database
        self.connect = connect

    async def run(self, operation: Callable[[Any], T], *, write: bool = False) -> T:
        """异步执行并等待完整事务，业务阶段名不包含 SQL 或参数。"""
        operation_name = getattr(operation, "__qualname__", type(operation).__name__)

        def transaction() -> T:
            """在线程内取得、使用和释放连接，取消不能提前归还在用连接。"""
            try:
                with chat_stage("business_db_connect", operation=operation_name):
                    connection = self.connect(
                        host=self.params.host,
                        port=self.params.port,
                        user=self.params.user,
                        password=self.params.password,
                        database=self.params.database,
                        charset="utf8mb4",
                        cursorclass=pymysql.cursors.DictCursor,
                        autocommit=False,
                        connect_timeout=5,
                        read_timeout=10,
                        write_timeout=10,
                    )
                with closing(connection):
                    with chat_stage("business_db_begin"):
                        connection.begin()
                    try:
                        with chat_stage("business_db_callback", operation=operation_name):
                            result = operation(connection)
                        with chat_stage("business_db_commit" if write else "business_db_rollback"):
                            if write:
                                connection.commit()
                            else:
                                connection.rollback()
                        return result
                    except BaseException:
                        # 驱动超时可能已断开连接，清理异常不能替换原始故障原因。
                        with suppress(pymysql.Error):
                            connection.rollback()
                        raise
            except pymysql.IntegrityError as error:
                raise AiError("AI_CONFIG_CONFLICT", status_code=409) from error
            except (pymysql.DatabaseError, pymysql.InterfaceError) as error:
                code = (
                    "AI_NOT_INITIALIZED"
                    if error.args[0] in {1146, 1054}
                    else "AI_DATABASE_UNAVAILABLE"
                )
                raise AiError(code, status_code=503) from error

        # Reads also own connections: cancellation must join their bounded worker
        # before callers may release a runtime lease or close its database pool.
        return await finish_database_write(transaction)


def query(connection, sql: str, args: tuple = (), *, one: bool = False):
    with connection.cursor() as cursor:
        cursor.execute(sql, args)
        return cursor.fetchone() if one else cursor.fetchall()


def sql_columns(columns: Iterable[str]) -> str:
    """引用代码定义的列名，避免 MySQL 保留字；值仍必须参数化传入。"""
    return ",".join(f"`{column}`" for column in columns)


def page_limit(limit: int) -> None:
    if isinstance(limit, bool) or not 1 <= limit <= 100:
        raise AiError("AI_INVALID_PAGE", status_code=422)
