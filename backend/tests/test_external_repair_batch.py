"""外委修理分批验收场景测试。

覆盖题目主链路：
电机/阀门分批验收 → 500 元付款请求与阀门退回并发 → 实付与退款可查 →
阀门二次验收回传故障结案核对 → 超时付款重发不得把退回阀门重新计入应付。
"""
from __future__ import annotations

import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.seed import SEED_ROWS as _ORIGINAL_SEED


def _reset_store():
    # test_cross_module 会 importlib.reload(app.store)，这里始终解析当前存活的
    # store 实例再重置，避免把数据写进已被替换的旧仓库。
    live_store = sys.modules["app.store"].store
    live_store._tables = copy.deepcopy(_ORIGINAL_SEED)


@pytest.fixture()
def svc():
    _reset_store()
    # 统一从注册表取服务：test_cross_module 会 reload store，注册表内实例
    # 通过 app.store.store 模块属性访问，始终跟随当前数据仓库。
    from app.services import service_for
    return service_for("external_repair")


ORDER_ID = 9  # seed 中的电机+阀门演示委外单


def _prepare_two_parts(svc):
    """登记电机/阀门返修凭证并完成拆件签收、各自验收合格。"""
    motor = svc.add_item(ORDER_ID, {"部件名称": "起升电机", "修理费用": 300})
    valve = svc.add_item(ORDER_ID, {"部件名称": "回流阀门", "修理费用": 200})
    svc.sign_item(ORDER_ID, motor["item_id"])
    svc.sign_item(ORDER_ID, valve["item_id"])
    svc.accept_item(ORDER_ID, motor["item_id"], "电机测试正常")
    svc.accept_item(ORDER_ID, valve["item_id"], "阀门初验合格")
    return motor, valve


class TestBatchAcceptance:
    def test_each_part_has_own_voucher_and_history(self, svc):
        """不同部件分别持有返修凭证，状态流转记录可追溯。"""
        motor, valve = _prepare_two_parts(svc)
        assert motor["voucher_no"] != valve["voucher_no"]
        assert motor["voucher_no"] == f"RC{ORDER_ID}-1"
        assert valve["voucher_no"] == f"RC{ORDER_ID}-2"
        assert motor["status"] == valve["status"] == "验收合格"
        actions = [step["动作"] for step in valve["history"]]
        assert actions == ["拆件登记", "拆件签收", "验收合格"]
        # 两件都合格时委外单整体验收通过
        order = svc.get_entry(ORDER_ID)
        assert order["status"] == "验收通过"

    def test_sign_twice_is_rejected(self, svc):
        motor, _ = _prepare_two_parts(svc)
        with pytest.raises(ValueError):
            svc.sign_item(ORDER_ID, motor["item_id"])

    def test_single_part_return_keeps_motor_voucher(self, svc):
        """单件退回不撤掉已合格电机的验收凭证。"""
        motor, valve = _prepare_two_parts(svc)
        svc.return_item(ORDER_ID, valve["item_id"], "车间发现阀门复漏")
        order = svc.get_entry(ORDER_ID)
        refreshed_motor = next(i for i in order["items"] if i["item_id"] == motor["item_id"])
        refreshed_valve = next(i for i in order["items"] if i["item_id"] == valve["item_id"])
        assert refreshed_motor["status"] == "验收合格"
        assert refreshed_motor["acceptance"][0]["凭证号"] == f"RC{ORDER_ID}-1-R1"
        assert refreshed_valve["status"] == "返修中"
        assert order["status"] == "返修中"
        # 阀门的历史里保留合格→退回的完整去向
        assert [s["动作"] for s in refreshed_valve["history"]][-1] == "退回厂商"


class TestPaymentConcurrency:
    def test_returned_part_cannot_enter_new_payment(self, svc):
        """阀门退回后，当前应付只剩电机 300 元，500 元请求被拒。"""
        _, valve = _prepare_two_parts(svc)
        svc.return_item(ORDER_ID, valve["item_id"], "阀门复漏")
        lines = svc.payable_lines(svc.get_entry(ORDER_ID))
        assert [line["部件名称"] for line in lines] == ["起升电机"]
        assert lines[0]["应付金额"] == 300.0
        with pytest.raises(ValueError, match="超过当前应付合计"):
            svc.create_payment_request(ORDER_ID, 500)

    def test_concurrent_return_skips_valve_at_payment_confirm(self, svc):
        """500 元付款请求在途时阀门被退回：确认支付只结算电机 300 元。"""
        _, valve = _prepare_two_parts(svc)
        request = svc.create_payment_request(ORDER_ID, 500)
        assert request["request_id"] == f"PAY-{ORDER_ID}-1"
        # 请求快照含两行应付
        assert {line["部件名称"] for line in request["lines"]} == {"起升电机", "回流阀门"}

        # 质检员并发办理阀门退回
        svc.return_item(ORDER_ID, valve["item_id"], "复漏退回")
        confirmed = svc.confirm_payment(ORDER_ID, request["request_id"])
        assert confirmed["实付合计"] == 300.0
        valve_line = next(line for line in confirmed["lines"] if line["部件名称"] == "回流阀门")
        assert valve_line["本次实付"] == 0.0
        assert "旧验收凭证不能付款" in valve_line["结算结果"]

        detail = svc.build_detail(ORDER_ID)
        motor = next(i for i in detail["items"] if i["部件名称"] == "起升电机")
        valve_item = next(i for i in detail["items"] if i["部件名称"] == "回流阀门")
        assert motor["paid_amount"] == 300.0
        assert valve_item["paid_amount"] == 0.0
        assert detail["money_summary"]["累计实付"] == 300.0
        assert detail["money_summary"]["当前应付"] == 0.0

    def test_paid_amount_turns_into_refund_instead_of_deletion(self, svc):
        """已实付的阀门再退回：金额不删除，转待退款，登记后可查。"""
        _, valve = _prepare_two_parts(svc)
        request = svc.create_payment_request(ORDER_ID, 500)
        svc.confirm_payment(ORDER_ID, request["request_id"])
        valve_item = next(i for i in svc.get_entry(ORDER_ID)["items"]
                          if i["item_id"] == valve["item_id"])
        assert valve_item["paid_amount"] == 200.0

        svc.return_item(ORDER_ID, valve["item_id"], "已通过的阀门复漏")
        valve_item = next(i for i in svc.get_entry(ORDER_ID)["items"]
                          if i["item_id"] == valve["item_id"])
        # 实付金额仍在，退款去向可查明
        assert valve_item["paid_amount"] == 200.0
        assert valve_item["refund_status"] == "待退款"
        assert valve_item["refund_amount"] == 200.0

        svc.register_refund(ORDER_ID, valve["item_id"])
        valve_item = next(i for i in svc.get_entry(ORDER_ID)["items"]
                          if i["item_id"] == valve["item_id"])
        assert valve_item["refund_status"] == "已退款"
        assert valve_item["paid_amount"] == 200.0  # 历史实付保留
        assert svc.money_summary(svc.get_entry(ORDER_ID))["已退款"] == 200.0

    def test_unpaid_return_part_is_cleanly_excluded(self, svc):
        """未付款阀门退回时不产生退款台账，仅退出应付。"""
        _, valve = _prepare_two_parts(svc)
        svc.return_item(ORDER_ID, valve["item_id"])
        valve_item = next(i for i in svc.get_entry(ORDER_ID)["items"]
                          if i["item_id"] == valve["item_id"])
        assert valve_item["refund_status"] == "无"
        assert valve_item["refund_amount"] == 0.0
        assert svc.money_summary(svc.get_entry(ORDER_ID))["待退款"] == 0.0


class TestRetryAndClosure:
    def test_timeout_retry_excludes_returned_valve(self, svc):
        """原付款请求超时后重发，已退回阀门不能重新计入应付。"""
        _, valve = _prepare_two_parts(svc)
        first = svc.create_payment_request(ORDER_ID, 500)
        svc.timeout_payment(ORDER_ID, first["request_id"])
        svc.return_item(ORDER_ID, valve["item_id"], "复漏退回")

        retried = svc.retry_payment(ORDER_ID)
        assert retried["request_id"] != first["request_id"]
        assert retried["原申请金额"] == 500.0
        # 退回阀门被剔除，重发请求自动收缩到电机的 300 元应付
        assert retried["amount"] == 300.0
        assert retried["剔除金额"] == 200.0
        assert "回流阀门" in retried["剔除说明"]
        assert [line["部件名称"] for line in retried["lines"]] == ["起升电机"]
        # 直接按原额 500 重提仍然被拦，旧验收凭证不能复活阀门应付
        with pytest.raises(ValueError, match="超过当前应付合计"):
            svc.create_payment_request(ORDER_ID, 500)
        # 超时请求记录仍然保留可查
        assert first["status"] == "已超时"

    def test_retry_when_nothing_payable_keeps_zero_request(self, svc):
        """所有部件均退回、当前应付为 0 时，重发生成 0 元请求并注明全额剔除。"""
        motor, valve = _prepare_two_parts(svc)
        first = svc.create_payment_request(ORDER_ID, 500)
        svc.timeout_payment(ORDER_ID, first["request_id"])
        svc.return_item(ORDER_ID, motor["item_id"])
        svc.return_item(ORDER_ID, valve["item_id"])
        retried = svc.retry_payment(ORDER_ID)
        assert retried["amount"] == 0.0
        assert retried["剔除金额"] == 500.0
        assert retried["lines"] == []
        assert "回流阀门" in retried["剔除说明"]

    def test_second_acceptance_reenables_payment_with_new_credential(self, svc):
        """阀门返修回厂二次验收后，凭新验收凭证可重新进入应付。"""
        _, valve = _prepare_two_parts(svc)
        svc.return_item(ORDER_ID, valve["item_id"], "复漏")
        item = svc.reaccept_item(ORDER_ID, valve["item_id"], "第二次验收合格")
        assert item["round"] == 2
        assert item["acceptance"][-1]["凭证号"] == f"RC{ORDER_ID}-2-R2"
        assert item["status"] == "验收合格"
        lines = svc.payable_lines(svc.get_entry(ORDER_ID))
        assert {line["部件名称"] for line in lines} == {"起升电机", "回流阀门"}

    def test_fault_closure_waits_for_part_in_repair(self, svc):
        """故障上报按返修凭证核对：返修中部件继续挂在原故障下。"""
        _, valve = _prepare_two_parts(svc)
        svc.return_item(ORDER_ID, valve["item_id"], "复漏")
        check = svc.fault_closure_check("1")
        assert check["can_close"] is False
        assert len(check["pending_parts"]) == 1
        assert check["pending_parts"][0]["部件名称"] == "回流阀门"
        assert "回流阀门" in check["message"]

    def test_fault_closure_eligible_after_second_acceptance(self, svc):
        """二次验收合格后故障具备结案资格，电机验收与实付记录仍可查。"""
        _, valve = _prepare_two_parts(svc)
        pay = svc.create_payment_request(ORDER_ID, 300)
        svc.confirm_payment(ORDER_ID, pay["request_id"])
        svc.return_item(ORDER_ID, valve["item_id"], "复漏")
        svc.reaccept_item(ORDER_ID, valve["item_id"], "二次验收合格")

        check = svc.fault_closure_check("1")
        assert check["can_close"] is True
        for order_view in check["orders"]:
            assert order_view["all_qualified"] is True

        detail = svc.build_detail(ORDER_ID)
        motor = next(i for i in detail["items"] if i["部件名称"] == "起升电机")
        assert motor["paid_amount"] == 300.0
        assert motor["acceptance"][0]["凭证号"] == f"RC{ORDER_ID}-1-R1"

    def test_closure_unknown_fault(self, svc):
        check = svc.fault_closure_check("9999")
        assert check["can_close"] is False
        assert "没有关联" in check["message"]

    def test_closure_requires_at_least_one_voucher(self, svc):
        """只关联空部件委外单时不能误判可结案，必须有返修凭证且全部合格。"""
        # seed 演示单 9 关联故障 1 但尚无部件登记
        check = svc.fault_closure_check("1")
        assert check["can_close"] is False
        assert check["fault_exists"] is True
        _prepare_two_parts(svc)
        # 两件均验收合格后才具备结案资格
        assert svc.fault_closure_check("1")["can_close"] is True
