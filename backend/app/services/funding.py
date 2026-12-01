"""资金使用领域服务：字段、状态和动作来自业务配置，拨付核对联动拨付差错待核联。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.funding_reconcile import funding_reconcile
from app.store import store


class FundingService(BaseModuleService):
    MODULE = "funding"
    ENTITY = "资金单"
    OPERATION_TERM = "确认使用"
    LIST_FIELDS = ["资金编号", "资金来源", "拨付金额", "使用项目", "拨付日期", "结余情况", "资金状态", "备注说明"]
    REQUIRED_FIELDS = ["资金编号", "资金来源", "拨付金额"]
    STATUS_ORDER = ["草稿", "待确认", "已拨付", "已结算"]
    ACTION_RULES = {"确认使用": "已拨付", "冻结资金": "草稿", "结算关闭": "已结算"}
    NEGATIVE_ACTIONS = []

    # 除通用状态动作外，资金复核域还可经统一动作接口办理更正/核准/分卷签发，
    # 与 /api/funding/* 专用接口走同一个 FundingReconcileService。
    DOMAIN_ACTIONS = {"提交更正", "核准更正", "驳回更正", "签发分卷"}

    def run_action(
        self,
        entry_id: int,
        action: str,
        remark: str | None = None,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        if action == "提交更正":
            correction, _slip, duplicated, message = funding_reconcile.submit_correction(
                funding_id=entry_id,
                correction_no=values.get("更正编号") or values.get("correction_no"),
                amount=values.get("更正金额") or values.get("amount"),
                credential=values.get("更正凭据") or values.get("credential"),
                submitter=values.get("提交人") or "财务",
                remark=remark or values.get("备注"),
            )
            if correction is None:
                return None, message
            entry = store.find(self.MODULE, entry_id)
            prefix = "同号更正未重复登记：" if duplicated else "更正已提交："
            return entry, f"{prefix}{message}"

        if action == "核准更正":
            correction_id = values.get("correction_id") or values.get("更正记录id") or values.get("correctionId")
            if correction_id is None:
                return None, "核准更正需要在 values 中提供 correction_id"
            correction, _slip, message = funding_reconcile.approve_correction(
                int(correction_id),
                approver=values.get("核准人") or "资金复核",
                remark=remark,
            )
            if correction is None:
                return None, message
            return store.find(self.MODULE, entry_id), message

        if action == "驳回更正":
            correction_id = values.get("correction_id") or values.get("更正记录id")
            if correction_id is None:
                return None, "驳回更正需要在 values 中提供 correction_id"
            correction, message = funding_reconcile.reject_correction(
                int(correction_id), approver=values.get("核准人") or "资金复核", remark=remark
            )
            if correction is None:
                return None, message
            return store.find(self.MODULE, entry_id), message

        if action == "签发分卷":
            scope_raw = values.get("scope_ids") or values.get("scopeIds") or values.get("核对范围")
            from app.services.funding_reconcile import _num_list

            volume = funding_reconcile.create_volume(
                title=values.get("分卷标题") or values.get("title"),
                scope_ids=_num_list(scope_raw),
                signer=values.get("签发人") or "编制组",
                remark=remark,
            )
            entry = store.find(self.MODULE, entry_id)
            return entry, (
                f"资金分卷 {volume['volume_no']} 已签发：覆盖 {volume['covered_count']} 笔、"
                f"{volume['covered_total_text']} 万元；待核坏项 {volume['excluded_count']} 张保留待核"
            )

        return super().run_action(entry_id, action, remark=remark, values=values)
