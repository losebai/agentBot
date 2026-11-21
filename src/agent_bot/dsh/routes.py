"""提供独立的 DSH 连通和提案交接接口，不开放执行权限。"""

import asyncio
import logging
import os
import re
import secrets
from contextlib import aclosing
from pathlib import Path
from typing import Annotated, TypeVar

from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, ValidationError
from starlette.responses import JSONResponse

from agent_bot.dsh.auth import require_dsh_token
from agent_bot.dsh.proposals import (
    ProposalDecisionInput,
    ProposalInbox,
    ProposalInput,
    ProposalSource,
    ProposalStorageError,
    VerificationInput,
)

logger = logging.getLogger(__name__)
_MAX_PROPOSAL_BYTES = 8192
_T = TypeVar("_T", bound=BaseModel)
_NO_STORE = {"Cache-Control": "no-store"}


async def _read_json(request: Request, model: type[_T], message: str) -> _T:
    """认证后逐块计数；验证失败不把正文写入错误响应。"""
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(415, "请求需要 application/json")
    body = bytearray()
    async with aclosing(request.stream()) as chunks:
        async for chunk in chunks:
            if len(body) + len(chunk) > _MAX_PROPOSAL_BYTES:
                raise HTTPException(413, "提案正文超过大小限制")
            body.extend(chunk)
    try:
        return model.model_validate_json(bytes(body))
    except ValidationError as error:
        raise HTTPException(422, message) from error


def install_dsh_api(
    app: FastAPI, *, admin_token: str, state_path: Path | None = None,
) -> ProposalInbox | None:
    """启用时返回同一收件箱，供宿主注入给已授权的管理端 Agent。"""
    if os.environ.get("AGENT_BOT_DSH_API_ENABLED") != "1":
        return None
    token = os.environ.get("AGENT_BOT_DSH_API_TOKEN", "")
    if not re.fullmatch(r"[!-~]{32,256}", token) or secrets.compare_digest(
        token.encode(), admin_token.encode(),
    ):
        logger.warning("DSH API 未启用：需要独立的 DSH 服务令牌")
        return None

    try:
        inbox = ProposalInbox(state_path)
    except ProposalStorageError:
        logger.warning("DSH 提案存储不可读，未启用交接 API；请检查本地快照")
        return None

    async def save(operation, *args, **kwargs):
        """磁盘操作在线程内串行，失败只影响 DSH 请求。"""
        try:
            return await asyncio.to_thread(operation, *args, **kwargs)
        except ProposalStorageError as error:
            raise HTTPException(503, "DSH 提案存储不可用", headers=_NO_STORE) from error

    def listing() -> JSONResponse:
        """两个入口共享同一快照，但各自认证。"""
        return JSONResponse(
            {"items": [item.model_dump(mode="json") for item in inbox.list()]},
            headers=_NO_STORE,
        )

    @app.get("/dsh/api/v1/status", include_in_schema=False)
    async def dsh_status(authorization: Annotated[str | None, Header()] = None) -> JSONResponse:
        """确认桥接凭据和协议版本，不检查 QQ、模型或数据库。"""
        require_dsh_token(authorization, token)
        return JSONResponse(
            {"service": "taobot", "protocol": 1,
             "capabilities": ["status", "improvement_proposals", "verification_reports"]},
            headers=_NO_STORE,
        )

    async def publish_proposal(request: Request, source: ProposalSource) -> JSONResponse:
        """登记待审查意图；来源由服务器指定，不解释提案正文。"""
        body = await _read_json(request, ProposalInput, "提案只接受不超过 500 字的 summary")
        proposal = await save(inbox.submit, body, source=source)
        return JSONResponse(
            {"status": "pending_review", "proposal": proposal.model_dump(mode="json")},
            status_code=202,
            headers=_NO_STORE,
        )

    @app.post("/dsh/api/v1/proposals", include_in_schema=False)
    async def submit_proposal(
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        """允许 DSH 登记建议，不授予管理或执行权限。"""
        require_dsh_token(authorization, token)
        return await publish_proposal(request, "dsh")

    if admin_token:
        @app.post("/dsh/manage/v1/proposals", include_in_schema=False)
        async def request_review(
            request: Request,
            authorization: Annotated[str | None, Header()] = None,
        ) -> JSONResponse:
            """允许管理员向 DSH 交接提案；免登录模式不开放此入口。"""
            require_dsh_token(authorization, admin_token)
            return await publish_proposal(request, "taobot_admin")

        @app.get("/dsh/manage/v1/proposals", include_in_schema=False)
        async def review_inbox(
            authorization: Annotated[str | None, Header()] = None,
        ) -> JSONResponse:
            """管理员可查看提案，不需要持有 DSH 机器令牌。"""
            require_dsh_token(authorization, admin_token)
            return listing()

        @app.post("/dsh/manage/v1/proposals/{proposal_id}/decision", include_in_schema=False)
        async def decide_proposal(
            proposal_id: str,
            request: Request,
            authorization: Annotated[str | None, Header()] = None,
        ) -> JSONResponse:
            """管理员只能处置提案状态，不会调用 DSH 或执行建议。"""
            require_dsh_token(authorization, admin_token)
            if not re.fullmatch(r"[a-f0-9]{32}", proposal_id):
                raise HTTPException(422, "提案编号无效")
            decision = await _read_json(request, ProposalDecisionInput, "提案处置格式无效")
            proposal = await save(inbox.decide, proposal_id, decision)
            if proposal is None:
                raise HTTPException(404, "提案不存在或已处置")
            logger.info("DSH proposal decided id=%s status=%s", proposal.id, proposal.status)
            return JSONResponse({"proposal": proposal.model_dump(mode="json")}, headers=_NO_STORE)

    @app.post("/dsh/api/v1/proposals/{proposal_id}/verification", include_in_schema=False)
    async def report_verification(
        proposal_id: str,
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        """接收 DSH 自报结果，不把报告当成沙箱证明或执行授权。"""
        require_dsh_token(authorization, token)
        if not re.fullmatch(r"[a-f0-9]{32}", proposal_id):
            raise HTTPException(422, "提案编号无效")
        result = await _read_json(request, VerificationInput, "验证结果格式无效")
        proposal = await save(inbox.record_verification, proposal_id, result)
        if proposal is None:
            raise HTTPException(404, "提案不存在、未接受或已有报告")
        logger.info("DSH verification reported id=%s status=%s", proposal.id, result.status)
        return JSONResponse({"proposal": proposal.model_dump(mode="json")}, headers=_NO_STORE)

    @app.get("/dsh/api/v1/proposals/{proposal_id}", include_in_schema=False)
    async def get_proposal(
        proposal_id: str,
        authorization: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        """按编号读取有限状态；响应不包含提案摘要、审查备注或报告文本。"""
        require_dsh_token(authorization, token)
        if not re.fullmatch(r"[a-f0-9]{32}", proposal_id):
            raise HTTPException(422, "提案编号无效")
        item = next((item for item in inbox.list() if item.id == proposal_id), None)
        if item is None:
            raise HTTPException(404, "提案不存在")
        return JSONResponse({
            "id": item.id,
            "status": item.status,
            "verification_status": item.verification.status if item.verification else None,
        }, headers=_NO_STORE)

    @app.get("/dsh/api/v1/proposals", include_in_schema=False)
    async def list_proposals(
        authorization: Annotated[str | None, Header()] = None,
    ) -> JSONResponse:
        """读取提案及人工处置结果，不触发实现或部署。"""
        require_dsh_token(authorization, token)
        return listing()

    return inbox
