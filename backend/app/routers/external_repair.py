"""外委修理专用接口：分批验收部件的状态流转、付款请求与故障结案核对。

通用资源路由仍负责委外单的列表/登记/旧版订单级动作；本路由只承载
部件级（返修凭证）与付款级的细分业务，状态判断全部委托领域服务。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from app.schemas import ActionResult
from app.services import service_for
from app.services.external_repair import ExternalRepairService

router = APIRouter(prefix="/api/external-repair", tags=["外委修理分批验收"])


def _service() -> ExternalRepairService:
    # 每次请求从注册表解析，避免测试 reload store 后持有过期单例
    instance = service_for("external_repair")
    assert isinstance(instance, ExternalRepairService)
    return instance


class ItemPayload(BaseModel):
    部件名称: str
    部件编号: str | None = None
    修理费用: float | str | None = 0
    操作人: str | None = ""


class ItemActionPayload(BaseModel):
    remark: str | None = ""
    operator: str | None = ""


class AcceptPayload(BaseModel):
    conclusion: str | None = ""
    operator: str | None = ""


class PaymentPayload(BaseModel):
    amount: float | str
    operator: str | None = ""


def _ok(message: str, entry: Any = None) -> ActionResult:
    return ActionResult(ok=True, message=message, entry=entry)


def _fail(error: ValueError) -> ActionResult:
    return ActionResult(ok=False, message=str(error))


@router.get("/orders/{order_id}/detail", response_model=dict)
def order_detail(order_id: int) -> dict[str, Any]:
    try:
        return _service().build_detail(order_id)
    except ValueError as error:
        return {"ok": False, "message": str(error)}


@router.post("/orders/{order_id}/items", response_model=ActionResult)
def add_item(order_id: int, payload: ItemPayload) -> ActionResult:
    try:
        item = _service().add_item(order_id, payload.model_dump())
        return _ok(f"返修凭证 {item['voucher_no']} 已建立，部件「{item['部件名称']}」等待拆件签收", item)
    except ValueError as error:
        return _fail(error)


@router.post("/orders/{order_id}/items/{item_id}/sign", response_model=ActionResult)
def sign_item(order_id: int, item_id: int, payload: ItemActionPayload) -> ActionResult:
    try:
        item = _service().sign_item(order_id, item_id, payload.operator or "")
        return _ok(f"部件「{item['部件名称']}」已拆件签收", item)
    except ValueError as error:
        return _fail(error)


@router.post("/orders/{order_id}/items/{item_id}/accept", response_model=ActionResult)
def accept_item(order_id: int, item_id: int, payload: AcceptPayload) -> ActionResult:
    try:
        item = _service().accept_item(order_id, item_id, payload.conclusion or "", payload.operator or "")
        credential = item["acceptance"][-1]["凭证号"]
        return _ok(f"部件「{item['部件名称']}」验收合格，验收凭证 {credential} 已开具", item)
    except ValueError as error:
        return _fail(error)


@router.post("/orders/{order_id}/items/{item_id}/reject", response_model=ActionResult)
def reject_item(order_id: int, item_id: int, payload: AcceptPayload) -> ActionResult:
    try:
        item = _service().reject_item(order_id, item_id, payload.conclusion or "", payload.operator or "")
        return _ok(f"部件「{item['部件名称']}」验收不合格，可办理退回厂商", item)
    except ValueError as error:
        return _fail(error)


@router.post("/orders/{order_id}/items/{item_id}/return", response_model=ActionResult)
def return_item(order_id: int, item_id: int, payload: ItemActionPayload) -> ActionResult:
    try:
        item = _service().return_item(order_id, item_id, payload.remark or "", payload.operator or "")
        tail = "，历史实付已转待退款" if item.get("refund_status") == "待退款" else "，未付款项退出应付"
        return _ok(f"部件「{item['部件名称']}」已退回厂商，同批其他部件凭证不受影响{tail}", item)
    except ValueError as error:
        return _fail(error)


@router.post("/orders/{order_id}/items/{item_id}/reaccept", response_model=ActionResult)
def reaccept_item(order_id: int, item_id: int, payload: AcceptPayload) -> ActionResult:
    try:
        item = _service().reaccept_item(order_id, item_id, payload.conclusion or "", payload.operator or "")
        credential = item["acceptance"][-1]["凭证号"]
        return _ok(f"部件「{item['部件名称']}」二次验收合格，新验收凭证 {credential} 可回传故障上报核对", item)
    except ValueError as error:
        return _fail(error)


@router.post("/orders/{order_id}/items/{item_id}/refund", response_model=ActionResult)
def register_refund(order_id: int, item_id: int, payload: ItemActionPayload) -> ActionResult:
    try:
        item = _service().register_refund(order_id, item_id, payload.operator or "")
        return _ok(f"部件「{item['部件名称']}」退款 {item['refund_amount']} 元已办结，实付历史保留可查", item)
    except ValueError as error:
        return _fail(error)


@router.get("/orders/{order_id}/payable", response_model=dict)
def payable_lines(order_id: int) -> dict[str, Any]:
    try:
        svc = _service()
        order = svc._get_order(order_id)
        return {"ok": True, "lines": svc.payable_lines(order),
                "summary": svc.money_summary(order)}
    except ValueError as error:
        return {"ok": False, "message": str(error)}


@router.post("/orders/{order_id}/payments", response_model=ActionResult)
def create_payment(order_id: int, payload: PaymentPayload) -> ActionResult:
    try:
        request = _service().create_payment_request(order_id, payload.amount, payload.operator or "")
        return _ok(
            f"付款请求 {request['request_id']} 已提交，金额 {request['amount']} 元，"
            f"覆盖 {len(request['lines'])} 个合格部件", request)
    except ValueError as error:
        return _fail(error)


@router.post("/orders/{order_id}/payments/{request_id}/confirm", response_model=ActionResult)
def confirm_payment(order_id: int, request_id: str) -> ActionResult:
    try:
        request = _service().confirm_payment(order_id, request_id)
        return _ok(
            f"付款请求 {request_id} 已支付，本次实付 {request['实付合计']} 元"
            + (f"，{request.get('备注', '')}" if request.get("备注") else ""), request)
    except ValueError as error:
        return _fail(error)


@router.post("/orders/{order_id}/payments/{request_id}/timeout", response_model=ActionResult)
def timeout_payment(order_id: int, request_id: str) -> ActionResult:
    try:
        request = _service().timeout_payment(order_id, request_id)
        return _ok(f"付款请求 {request_id} 已标记超时，请求记录保留，可重发", request)
    except ValueError as error:
        return _fail(error)


@router.post("/orders/{order_id}/payments/retry", response_model=ActionResult)
def retry_payment(order_id: int, payload: ItemActionPayload) -> ActionResult:
    try:
        request = _service().retry_payment(order_id, payload.operator or "")
        extra = f"，剔除 {request['剔除金额']} 元退回部件" if request.get("剔除金额") else ""
        return _ok(
            f"付款请求已按当前合格部件重发为 {request['request_id']}，金额 {request['amount']} 元"
            f"{extra}，退回部件未计入应付", request)
    except ValueError as error:
        return _fail(error)


@router.get("/faults/{fault_id}/closure", response_model=dict)
def fault_closure(fault_id: str) -> dict[str, Any]:
    return _service().fault_closure_check(fault_id)
