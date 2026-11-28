"""外委修理领域服务。

委外单支持「分批验收」：厂商返还的每个部件单独登记返修凭证，凭证内部保留
拆件签收、验收合格、退回厂商等状态流转记录，供故障上报核对修复和后续处置。

关键约束：
- 单件退回只改变该部件的状态与去向，不撤掉同批其他部件（如已合格电机）的验收凭证；
- 付款请求只能依据「当前验收合格且未结清」的部件生成应付明细，已退回部件凭旧
  验收凭证不能再发起或重发计入新付款；
- 已经实际结算的金额不会被退回动作删除，而是转记为该部件的待退款/已退款台账；
- 故障上报按返修凭证核对可结案部件，仍在返修的部件继续挂在原故障下处理。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService

# 部件级状态机
ITEM_STATUS_ORDER = ["待签收", "已签收", "验收合格", "验收不合格", "返修中"]
# 可以发起退回厂商的部件状态
RETURNABLE_STATUSES = {"已签收", "验收合格", "验收不合格"}
# 只有验收合格的部件才允许进入应付
PAYABLE_STATUS = "验收合格"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _money(value: Any) -> float:
    return round(float(value or 0), 2)


class ExternalRepairService(BaseModuleService):
    MODULE = "external_repair"
    ENTITY = "委外单"
    OPERATION_TERM = "验收修理"
    LIST_FIELDS = ["委外设备", "故障描述", "委外厂商", "关联故障", "送修日期", "预计取回", "修理报价", "验收结论", "备注说明"]
    REQUIRED_FIELDS = ["委外设备", "故障描述", "委外厂商"]
    STATUS_ORDER = ["草稿", "待验收", "验收通过", "验收不通过", "返修中"]
    ACTION_RULES = {"验收修理": "验收通过", "退回重修": "草稿", "结算费用": "待验收"}
    NEGATIVE_ACTIONS = []

    # ------------------------------------------------------------------
    # 通用动作保持向后兼容：旧的订单级动作仍可在通用资源路由上执行
    # ------------------------------------------------------------------
    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry, message = super().run_action(entry_id, action)
        if entry is not None:
            # 返修中仍属于车间待处理环节，不能当成终态
            entry["pending"] = entry.get("status") in ("草稿", "待验收", "返修中")
        return entry, message

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is not None:
            entry.setdefault("items", [])
            entry.setdefault("payment_requests", [])
        return entry, missing

    # ==================================================================
    # 分批验收：部件登记、签收、验收、退回、二次验收
    # ==================================================================
    def _get_order(self, order_id: int) -> dict[str, Any]:
        order = self.store.find(self.MODULE, order_id)
        if order is None:
            raise ValueError(f"{self.ENTITY} {order_id} 不存在或已归档")
        order.setdefault("items", [])
        order.setdefault("payment_requests", [])
        return order

    def _find_item(self, order: dict[str, Any], item_id: int) -> dict[str, Any]:
        for item in order.get("items", []):
            if int(item.get("item_id", 0)) == item_id:
                return item
        raise ValueError(f"部件 {item_id} 不在委外单 {order['id']} 的返修凭证范围内")

    @staticmethod
    def _append_history(item: dict[str, Any], action: str, source: str, target: str,
                        operator: str = "", remark: str = "") -> None:
        item.setdefault("history", []).append({
            "时间": _now(),
            "动作": action,
            "从状态": source,
            "到状态": target,
            "操作人": operator or "质检员",
            "备注": remark,
        })

    def add_item(self, order_id: int, values: dict[str, Any]) -> dict[str, Any]:
        """拆件登记：厂商返还的每个部件单独建一张返修凭证。"""
        order = self._get_order(order_id)
        name = str(values.get("部件名称") or "").strip()
        if not name:
            raise ValueError("缺少必填字段：部件名称")
        items = order["items"]
        item_id = max((int(row.get("item_id", 0)) for row in items), default=0) + 1
        voucher_no = f"RC{order_id}-{item_id}"
        item = {
            "item_id": item_id,
            "部件编号": str(values.get("部件编号") or f"PART-{item_id}"),
            "部件名称": name,
            "修理费用": _money(values.get("修理费用")),
            "voucher_no": voucher_no,
            "status": "待签收",
            "round": 0,
            "acceptance": [],
            "paid_amount": 0.0,
            "payment_status": "未付款",
            "refund_status": "无",
            "refund_amount": 0.0,
            "history": [],
        }
        self._append_history(item, "拆件登记", "—", "待签收",
                             str(values.get("操作人") or ""), "厂商返还部件，建立返修凭证")
        items.append(item)
        return item

    def sign_item(self, order_id: int, item_id: int, operator: str = "") -> dict[str, Any]:
        """拆件签收：车间确认实物到厂。"""
        order = self._get_order(order_id)
        item = self._find_item(order, item_id)
        if item["status"] != "待签收":
            raise ValueError(f"部件「{item['部件名称']}」当前为{item['status']}，不能重复拆件签收")
        source = item["status"]
        item["status"] = "已签收"
        self._append_history(item, "拆件签收", source, "已签收", operator)
        return item

    def accept_item(self, order_id: int, item_id: int, conclusion: str = "",
                    operator: str = "") -> dict[str, Any]:
        """验收合格：开具本轮验收凭证，部件进入可付款范围。"""
        order = self._get_order(order_id)
        item = self._find_item(order, item_id)
        if item["status"] not in ("已签收", "返修中"):
            raise ValueError(
                f"部件「{item['部件名称']}」当前为{item['status']}，须先签收或返修回厂后再验收")
        source = item["status"]
        item["round"] = int(item.get("round", 0)) + 1
        round_no = item["round"]
        credential = f"{item['voucher_no']}-R{round_no}"
        item["status"] = PAYABLE_STATUS
        item.setdefault("acceptance", []).append({
            "round": round_no,
            "凭证号": credential,
            "验收结论": conclusion or "验收合格",
            "验收人员": operator or "质检员",
            "验收时间": _now(),
        })
        self._append_history(item, "二次验收合格" if round_no > 1 else "验收合格",
                             source, PAYABLE_STATUS, operator,
                             f"验收凭证 {credential}")
        self._refresh_order_status(order)
        return item

    def reject_item(self, order_id: int, item_id: int, conclusion: str = "",
                    operator: str = "") -> dict[str, Any]:
        """验收不合格：记录不合格结论，等待退回厂商。"""
        order = self._get_order(order_id)
        item = self._find_item(order, item_id)
        if item["status"] != "已签收":
            raise ValueError(f"部件「{item['部件名称']}」当前为{item['status']}，不能登记验收不合格")
        source = item["status"]
        item["status"] = "验收不合格"
        item.setdefault("acceptance", []).append({
            "round": int(item.get("round", 0)) + 1,
            "凭证号": f"{item['voucher_no']}-R{item['round']}",
            "验收结论": conclusion or "验收不合格",
            "验收人员": operator or "质检员",
            "验收时间": _now(),
        })
        self._append_history(item, "验收不合格", source, "验收不合格", operator, conclusion)
        self._refresh_order_status(order)
        return item

    def return_item(self, order_id: int, item_id: int, reason: str = "",
                    operator: str = "") -> dict[str, Any]:
        """退回厂商：单件退回不影响同批其他部件的验收凭证和付款记录。

        已实际结算的金额不删除：若该部件已有实付，转记为「待退款」，
        后续可登记退款；未付款的部件则直接退出应付范围。
        """
        order = self._get_order(order_id)
        item = self._find_item(order, item_id)
        if item["status"] not in RETURNABLE_STATUSES:
            raise ValueError(f"部件「{item['部件名称']}」当前为{item['status']}，不能退回厂商")
        source = item["status"]
        item["status"] = "返修中"
        self._append_history(item, "退回厂商", source, "返修中", operator,
                             reason or "车间复检异常，退回原厂返修")
        paid = _money(item.get("paid_amount"))
        if paid > 0 and item.get("refund_status") != "已退款":
            # 实付金额保留在 paid_amount 中，仅增加退款去向，绝不直接删掉
            item["refund_status"] = "待退款"
            item["refund_amount"] = paid
        order["status"] = "返修中"
        order["pending"] = True
        order["abnormal"] = True
        return item

    def reaccept_item(self, order_id: int, item_id: int, conclusion: str = "",
                      operator: str = "") -> dict[str, Any]:
        """返修回厂后的第二次验收：开具新一轮验收凭证，可重新进入应付范围。"""
        order = self._get_order(order_id)
        item = self._find_item(order, item_id)
        if item["status"] != "返修中":
            raise ValueError(f"部件「{item['部件名称']}」当前为{item['status']}，须处于返修中才能二次验收")
        return self.accept_item(order_id, item_id, conclusion or "二次验收合格", operator)

    def register_refund(self, order_id: int, item_id: int, operator: str = "") -> dict[str, Any]:
        """财务登记退款：把待退款确认为已退款，实付历史仍然保留可查。"""
        order = self._get_order(order_id)
        item = self._find_item(order, item_id)
        if item.get("refund_status") != "待退款":
            raise ValueError(f"部件「{item['部件名称']}」没有待退款金额，无需办理退款")
        item["refund_status"] = "已退款"
        self._append_history(item, "登记退款", item["status"], item["status"], operator,
                             f"退款 {_money(item.get('refund_amount'))} 元已办结")
        return item

    # ==================================================================
    # 付款请求：应付只认真实有效的合格部件，退回件不能凭旧凭证混入
    # ==================================================================
    def payable_lines(self, order: dict[str, Any]) -> list[dict[str, Any]]:
        """返回当前可付款明细：验收合格且仍有未结金额的部件。"""
        lines: list[dict[str, Any]] = []
        for item in order.get("items", []):
            if item.get("status") != PAYABLE_STATUS:
                continue
            outstanding = round(_money(item.get("修理费用")) - _money(item.get("paid_amount")), 2)
            if outstanding > 0:
                lines.append({
                    "item_id": item["item_id"],
                    "部件名称": item["部件名称"],
                    "凭证号": item["voucher_no"],
                    "应付金额": outstanding,
                })
        return lines

    def create_payment_request(self, order_id: int, amount: Any,
                               operator: str = "") -> dict[str, Any]:
        """提交付款请求。

        并发安全要点：每次提交都按「当前」合格部件重算应付，已退回/返修中的
        部件不在应付明细内，因此超时重发也不会把退回部件重新计入。
        """
        order = self._get_order(order_id)
        amount = _money(amount)
        if amount < 0:
            raise ValueError("付款金额不能为负数")
        lines = self.payable_lines(order)
        payable_total = round(sum(line["应付金额"] for line in lines), 2)
        if amount > 0 and not lines:
            blocked = [f"「{item['部件名称']}」({item['status']})"
                       for item in order["items"] if item.get("status") != PAYABLE_STATUS]
            raise ValueError("当前没有验收合格且未结清的部件可发起付款" +
                             (f"；{ '、'.join(blocked) }不能凭旧验收凭证计入应付" if blocked else ""))
        if amount > payable_total + 0.001:
            blocked = [f"「{item['部件名称']}」已{item['status']}"
                       for item in order["items"] if item.get("status") != PAYABLE_STATUS]
            hint = f"；{ '、'.join(blocked) }，不能再凭之前的验收凭证发起该部分付款" if blocked else ""
            raise ValueError(
                f"付款金额 {amount} 元超过当前应付合计 {payable_total} 元{hint}")
        seq = len(order["payment_requests"]) + 1
        request_id = f"PAY-{order_id}-{seq}"
        # 按应付明细顺序分摊金额，并对部件状态做快照，供支付确认时复核
        remain = amount
        snapshot: list[dict[str, Any]] = []
        for line in lines:
            part = round(min(remain, line["应付金额"]), 2)
            if part <= 0:
                break
            snapshot.append({
                "item_id": line["item_id"],
                "部件名称": line["部件名称"],
                "凭证号": line["凭证号"],
                "金额": part,
                "快照状态": PAYABLE_STATUS,
                "本次实付": 0.0,
                "结算结果": "",
            })
            remain = round(remain - part, 2)
        request = {
            "request_id": request_id,
            "amount": amount,
            "status": "在途",
            "提交人": operator or "财务",
            "提交时间": _now(),
            "支付时间": "",
            "lines": snapshot,
        }
        order["payment_requests"].append(request)
        return request

    def confirm_payment(self, order_id: int, request_id: str) -> dict[str, Any]:
        """确认支付：逐行复核部件当下状态，并发期间被退回的部件跳过不付。"""
        order = self._get_order(order_id)
        request = self._find_request(order, request_id)
        if request["status"] != "在途":
            raise ValueError(f"付款请求 {request_id} 当前为{request['status']}，不能确认支付")
        settled = 0.0
        skipped: list[str] = []
        for line in request["lines"]:
            item = self._find_item(order, int(line["item_id"]))
            if item.get("status") != PAYABLE_STATUS:
                # 与质检员退回并发：旧凭证失效，该行不付款，但请求记录保留可查
                line["结算结果"] = f"跳过：部件已{item.get('status')}，旧验收凭证不能付款"
                line["本次实付"] = 0.0
                skipped.append(item["部件名称"])
                continue
            pay = round(min(_money(line["金额"]),
                            _money(item["修理费用"]) - _money(item["paid_amount"])), 2)
            item["paid_amount"] = round(_money(item.get("paid_amount")) + pay, 2)
            item["payment_status"] = "已付款" if item["paid_amount"] >= _money(item["修理费用"]) else "部分付款"
            line["本次实付"] = pay
            line["结算结果"] = "已支付"
            settled = round(settled + pay, 2)
        request["status"] = "已支付"
        request["支付时间"] = _now()
        request["实付合计"] = settled
        if skipped:
            request["备注"] = f"并发退回未付款部件：{'、'.join(skipped)}"
        return request

    def timeout_payment(self, order_id: int, request_id: str) -> dict[str, Any]:
        """付款请求超时：仅置为超时，不删除请求，重发时按最新应付重算。"""
        order = self._get_order(order_id)
        request = self._find_request(order, request_id)
        if request["status"] != "在途":
            raise ValueError(f"付款请求 {request_id} 当前为{request['status']}，不能标记超时")
        request["status"] = "已超时"
        return request

    def retry_payment(self, order_id: int, operator: str = "") -> dict[str, Any]:
        """超时重发：以原请求金额为申请额，但应付明细按当下状态重新生成。

        重发期间若部件已被退回，申请额自动收缩到当前应付，被剔除的金额和
        部件记录在请求上，保证退回部件不会被重新计入应付。
        """
        order = self._get_order(order_id)
        timed_out = [r for r in order["payment_requests"] if r["status"] == "已超时"]
        if not timed_out:
            raise ValueError("没有已超时的付款请求可供重发")
        latest = timed_out[-1]
        requested = _money(latest["amount"])
        payable_total = round(sum(line["应付金额"] for line in self.payable_lines(order)), 2)
        amount = min(requested, payable_total)
        request = self.create_payment_request(order_id, amount, operator)
        request["原申请金额"] = requested
        if requested > payable_total:
            excluded = [
                f"「{item['部件名称']}」{_money(item.get('修理费用'))}元（{item['status']}）"
                for item in order["items"] if item.get("status") != PAYABLE_STATUS
            ]
            request["剔除金额"] = round(requested - amount, 2)
            request["剔除说明"] = (
                "重发时以下部件不再具备付款资格：" + "、".join(excluded)
                if excluded else "原申请金额超出当前应付，已收缩")
        return request

    def _find_request(self, order: dict[str, Any], request_id: str) -> dict[str, Any]:
        for request in order.get("payment_requests", []):
            if request.get("request_id") == request_id:
                return request
        raise ValueError(f"付款请求 {request_id} 不存在")

    # ==================================================================
    # 汇总与故障结案核对
    # ==================================================================
    def _refresh_order_status(self, order: dict[str, Any]) -> None:
        statuses = [item.get("status") for item in order.get("items", [])]
        if not statuses:
            return
        if any(status == "返修中" for status in statuses):
            order["status"] = "返修中"
            order["pending"] = True
        elif all(status == PAYABLE_STATUS for status in statuses):
            order["status"] = "验收通过"
            order["pending"] = False
        elif any(status in ("验收不合格",) for status in statuses):
            order["status"] = "验收不通过"
            order["pending"] = True
        else:
            order["status"] = "待验收"
            order["pending"] = True

    def money_summary(self, order: dict[str, Any]) -> dict[str, float]:
        items = order.get("items", [])
        paid = round(sum(_money(item.get("paid_amount")) for item in items), 2)
        refund_due = round(sum(_money(item.get("refund_amount"))
                               for item in items if item.get("refund_status") == "待退款"), 2)
        refunded = round(sum(_money(item.get("refund_amount"))
                             for item in items if item.get("refund_status") == "已退款"), 2)
        payable = round(sum(line["应付金额"] for line in self.payable_lines(order)), 2)
        return {
            "报价合计": round(sum(_money(item.get("修理费用")) for item in items), 2),
            "当前应付": payable,
            "累计实付": paid,
            "待退款": refund_due,
            "已退款": refunded,
        }

    def build_detail(self, order_id: int) -> dict[str, Any]:
        order = self._get_order(order_id)
        detail = dict(order)
        detail["money_summary"] = self.money_summary(order)
        detail["payable_lines"] = self.payable_lines(order)
        return detail

    def fault_closure_check(self, fault_id: str | int) -> dict[str, Any]:
        """故障上报结案核对：按返修凭证确认可结案部件，返修中部件继续挂单。"""
        fault_id = str(fault_id)
        fault = self.store.find("fault_report", int(fault_id)) if fault_id.isdigit() else None
        orders = [
            row for row in self.store.rows(self.MODULE)
            if str(row.get("关联故障") or "") == fault_id
        ]
        order_views: list[dict[str, Any]] = []
        pending_parts: list[dict[str, Any]] = []
        has_voucher = False
        for order in orders:
            qualified, pending = [], []
            if order.get("items"):
                has_voucher = True
            for item in order.get("items", []):
                view = {
                    "item_id": item["item_id"],
                    "部件名称": item["部件名称"],
                    "凭证号": item["voucher_no"],
                    "status": item["status"],
                    "round": item.get("round", 0),
                }
                if item.get("status") == PAYABLE_STATUS:
                    qualified.append(view)
                else:
                    pending.append(view)
                    pending_parts.append({**view, "order_id": order["id"]})
            order_views.append({
                "order_id": order["id"],
                "委外厂商": order.get("委外厂商"),
                "qualified_parts": qualified,
                "pending_parts": pending,
                "all_qualified": bool(order.get("items")) and not pending,
            })
        can_close = has_voucher and not pending_parts
        message = (
            "关联外委部件均已验收合格，具备结案资格"
            if can_close else
            "仍有部件在返修或验收流程中，需继续挂在原故障下处理："
            + "、".join(f"{p['部件名称']}({p['status']})" for p in pending_parts)
        ) if order_views else "该故障单没有关联的外委修理返修凭证，无法按外委验收核对结案"
        return {
            "fault_id": fault_id,
            "fault_exists": fault is not None,
            "can_close": can_close,
            "orders": order_views,
            "pending_parts": pending_parts,
            "message": message,
        }
