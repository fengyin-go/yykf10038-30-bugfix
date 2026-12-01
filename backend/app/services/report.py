"""年度报告领域服务：状态动作来自业务配置；审定发布时固化拨付采用依据。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.funding_reconcile import funding_reconcile


class ReportService(BaseModuleService):
    MODULE = "report"
    ENTITY = "报告"
    OPERATION_TERM = "提交审核"
    LIST_FIELDS = ["报告年份", "报告类型", "报告内容", "编制单位", "编制日期", "审定人员", "报告状态", "备注说明"]
    REQUIRED_FIELDS = ["报告年份", "报告类型", "报告内容"]
    STATUS_ORDER = ["草稿", "待审核", "已审定", "已发布"]
    ACTION_RULES = {"提交审核": "已审定", "修订内容": "待审核", "审定发布": "已发布"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        remark: str | None = None,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry, message = super().run_action(entry_id, action, remark=remark, values=values)
        if action == "审定发布" and entry is not None:
            # 发布时可见实际采用的拨付凭证与更正凭据（不可变核对版本支撑）
            basis = funding_reconcile.build_publish_basis(entry, actor=entry.get("审定人员") or "编制员")
            entry["funding_publish_basis"] = basis
            message = (
                f"{message}；拨付核对版本 {basis['check_no']}（v{basis['version']}）已随发布归档："
                f"实际采用拨付凭证/更正凭据 {len(basis['adopted_vouchers'])} 笔、"
                f"可核合计 {basis['valid_total_text']} 万元，发布时待核联 {basis['pending_count']} 张"
            )
        return entry, message
