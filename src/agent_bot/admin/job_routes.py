"""认证的定时任务运维接口，复用已有任务存储，网页不接管后台进程。"""

from contextlib import asynccontextmanager
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict

from agent_bot.ai.errors import AiError
from agent_bot.jobs.store import JobStore


class JobCancellation(BaseModel):
    """提交所见状态；已完成的周期执行仍可关闭周期，不能将旧任务重跑。"""

    model_config = ConfigDict(extra='forbid')
    expected_status: Literal['PENDING', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED']


def install_job_routes(router: APIRouter, runtime):
    """共享外层管理员认证与宿主数据库租约，不依赖 QQ 插件是否启用。"""
    @asynccontextmanager
    async def store(*, read_only=False):
        """使用宿主持有的业务连接池，不接收网页指定的数据库或执行权限。"""
        async with runtime.lease(read_only=read_only):
            memories = getattr(runtime, 'tagged_memory_store', None)
            if memories is None:
                raise AiError('AUTONOMY_UNAVAILABLE', status_code=503)
            yield JobStore(memories._params, connect=memories._connect)

    @router.get('/jobs')
    async def jobs(page: int = Query(1, ge=1), limit: int = Query(20, ge=1, le=100),
                   status: Literal['PENDING', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED']
                   | None = None):
        """分页按状态查看定时任务，成功与已投递分开呈现。"""
        async with store(read_only=True) as tasks:
            return await tasks.admin_list(page=page, limit=limit, status=status)

    @router.get('/jobs/{id}')
    async def detail(id: str):
        """详情返回正文、结果及尝试记录，不开放租约令牌或系统提示。"""
        async with store(read_only=True) as tasks:
            value = await tasks.admin_inspect_series(id)
            value['attempts'] = [{key: row[key] for key in (
                'job_id', 'status', 'started_at', 'lease_expires_at', 'completed_at',
                'error_code',
            )} for row in value['attempts']]
            return value

    @router.post('/jobs/{id}/cancel')
    async def cancel(id: str, body: JobCancellation):
        """取消不撤回已发送消息，也不承诺撤回已开始的模型或工具副作用。"""
        async with store() as tasks:
            return await tasks.admin_cancel(id, expected_status=body.expected_status)
