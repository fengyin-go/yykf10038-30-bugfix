"""拨付汇总核对领域服务：拨付差错待核联、同号更正、核对版本与资金分卷。

一条主线（与本期核对场景一致）：

1. 拨付金额经 ``amounts.parse_amount`` 按「万元小数」口径解析；
   无法解析的坏项（如手写「十二万元」）开立 **拨付差错待核联**，
   有效凭证继续计入可核合计，坏项绝不按 0 元审定。
2. 财务就原凭证提交更正凭据（12.01 万元）；**同号更正重复提交只记一次**，
   更正未核准前不进入合计；核准后以更正小数金额替代原凭证口径，
   每张凭证最多贡献一个金额，不重复叠加。
3. 每次核对/签发/发布都留一条 **不可变核对版本（快照）**，
   旧版本保留当时的异常原因与有效合计；已签发分卷固定当时取数版本，
   后到的更正只产生新版本，不改写已签分卷（两个取数版本在途）。
4. 资金分卷可在坏项未办结时先签发为「仅覆盖已核凭证」的分卷
   （覆盖 0.01 万元独立凭证），坏项始终保留在资金使用的待核联中。
"""
from __future__ import annotations

import threading
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.services.amounts import format_decimal, parse_amount, sum_amounts_wan
from app.store import store

SLIP_KIND = "拨付差错待核联"
DISBURSED_STATUSES = ("已拨付", "已结算")

# 待核联状态
SLIP_OPEN_PENDING = "待更正"
SLIP_CORRECTION_PENDING = "更正待核准"
SLIP_CORRECTION_APPROVED = "已核准待重送"
SLIP_REJECTED = "更正被驳回"
SLIP_RESOLVED = "已核正"

CORRECTION_PENDING = "待核准"
CORRECTION_APPROVED = "已核准"
CORRECTION_REJECTED = "已驳回"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _next_id(table: str) -> int:
    return max((int(row.get("id", 0)) for row in store.rows(table)), default=0) + 1


def _num_list(value: Any) -> list[int] | None:
    """把 query/body 里的 scope_ids（list 或 "1,2" 字符串）规范成 int 列表。"""
    if value is None:
        return None
    if isinstance(value, str):
        parts = [part.strip() for part in value.split(",") if part.strip()]
        return [int(part) for part in parts] if parts else None
    if isinstance(value, (list, tuple)):
        return [int(item) for item in value if item is not None and str(item).strip() != ""]
    return [int(value)]


class FundingReconcileService:
    """拨付汇总核对：所有状态流转只在这里发生，路由层只做分派。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ 仓储

    @property
    def slips(self) -> list[dict[str, Any]]:
        return store.rows("_funding_slip")

    @property
    def corrections(self) -> list[dict[str, Any]]:
        return store.rows("_funding_correction")

    @property
    def checks(self) -> list[dict[str, Any]]:
        return store.rows("_funding_check")

    @property
    def volumes(self) -> list[dict[str, Any]]:
        return store.rows("_funding_volume")

    def _corrections_for(self, *, funding_id: int | None = None, slip_id: int | None = None) -> list[dict[str, Any]]:
        rows = self.corrections
        if funding_id is not None:
            rows = [c for c in rows if int(c.get("funding_id", -1)) == int(funding_id)]
        if slip_id is not None:
            rows = [c for c in rows if int(c.get("slip_id", -1)) == int(slip_id)]
        return sorted(rows, key=lambda c: int(c.get("id", 0)))

    def _slip_view(self, slip: dict[str, Any], *, include_corrections: bool = True) -> dict[str, Any]:
        corrs = self._corrections_for(slip_id=int(slip["id"]))
        latest = corrs[-1] if corrs else None
        voucher = store.find("funding", int(slip.get("funding_id", -1)))
        view: dict[str, Any] = dict(slip)
        view["kind"] = SLIP_KIND
        view["corrections"] = [dict(c) for c in corrs] if include_corrections else [
            {k: c.get(k) for k in ("id", "correction_no", "amount_wan", "amount_decimal",
                                   "status", "credential", "submitter", "created_at", "approved_at")}
            for c in corrs
        ]
        view["latest_correction"] = dict(latest) if latest else None
        if latest and latest.get("status") == CORRECTION_PENDING:
            view["pending_amount_wan"] = latest.get("amount_wan")
        else:
            view["pending_amount_wan"] = None
        view["voucher"] = None
        if voucher is not None:
            view["voucher"] = {
                "id": voucher.get("id"),
                "资金编号": voucher.get("资金编号"),
                "资金来源": voucher.get("资金来源"),
                "使用项目": voucher.get("使用项目"),
                "拨付日期": voucher.get("拨付日期"),
                "status": voucher.get("status"),
                "拨付金额": voucher.get("拨付金额"),
            }
        return view

    def list_slips(self, *, status: str | None = None, open_only: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            rows = sorted(self.slips, key=lambda s: int(s.get("id", 0)), reverse=True)
            views = [self._slip_view(s) for s in rows]
        if status:
            views = [v for v in views if v.get("status") == status]
        if open_only:
            views = [v for v in views if v.get("open")]
        return views

    def get_slip(self, slip_id: int) -> dict[str, Any] | None:
        slip = next((s for s in self.slips if int(s.get("id", 0)) == int(slip_id)), None)
        return self._slip_view(slip) if slip is not None else None

    # ------------------------------------------------------------- 范围与解析

    def resolve_scope(
        self,
        *,
        scope_ids: list[int] | None,
        report: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], list[int], str]:
        """返回范围内资金行、缺失 id、scope_key。"""
        rows_all = store.rows("funding")
        if scope_ids is not None:
            wanted = [int(i) for i in scope_ids]
            wanted_set = set(wanted)
            rows = [r for r in rows_all if int(r.get("id", 0)) in wanted_set]
            found = {int(r.get("id", 0)) for r in rows}
            missing = [i for i in wanted if i not in found]
            key = "ids:" + ",".join(str(i) for i in sorted(wanted_set))
            return rows, missing, key
        if report is not None and report.get("funding_scope_ids"):
            return self.resolve_scope(scope_ids=_num_list(report["funding_scope_ids"]), report=None)
        return list(rows_all), [], "all"

    def _fingerprint(self, items: list[dict[str, Any]]) -> str:
        # 只取业务取数状态（解析结果/有效金额/更正及其核准状态），
        # 不含待核联工作流标签，避免销项等标签变化产生无意义的核对版本。
        return "|".join(
            f"{i['funding_id']}:{i.get('effective_amount_decimal') or 'BAD'}:"
            f"{i.get('latest_correction_id') or '-'}:{i.get('latest_correction_status') or '-'}"
            f":{1 if i['parseable'] else 0}"
            for i in items
        )

    def reconcile(
        self,
        *,
        scope_ids: list[int] | None = None,
        report_id: int | None = None,
    ) -> dict[str, Any]:
        """计算一份拨付汇总（不写核对快照），并幂等开立/刷新待核联。"""
        with self._lock:
            report = store.find("report", report_id) if report_id is not None else None
            rows, missing, scope_key = self.resolve_scope(scope_ids=scope_ids, report=report)
            scope_ids_resolved = [int(r["id"]) for r in rows]

            slip_by_funding: dict[int, dict[str, Any]] = {
                int(s["funding_id"]): s for s in self.slips if s.get("funding_id") is not None
            }

            items: list[dict[str, Any]] = []
            valid_decimals: list[Decimal] = []
            for row in rows:
                fid = int(row.get("id", 0))
                raw_amount = row.get("拨付金额")
                parsed = parse_amount(raw_amount)
                corrs = self._corrections_for(funding_id=fid)
                latest_corr = corrs[-1] if corrs else None
                approved = [c for c in corrs if c.get("status") == CORRECTION_APPROVED]
                effective_corr = approved[-1] if approved else None

                if effective_corr is not None:
                    effective_decimal = Decimal(effective_corr["amount_decimal"])
                    effective_wan = float(effective_decimal)
                    basis = "更正凭据"
                    basis_no = effective_corr.get("correction_no")
                    basis_credential = effective_corr.get("credential")
                elif parsed["parseable"]:
                    effective_decimal = Decimal(parsed["amount_decimal"])
                    effective_wan = parsed["value_wan"]
                    basis = "拨付凭证"
                    basis_no = row.get("资金编号")
                    basis_credential = row.get("备注说明")
                else:
                    effective_decimal = None
                    effective_wan = None
                    basis = None
                    basis_no = None
                    basis_credential = None

                is_disbursed = row.get("status") in DISBURSED_STATUSES
                counted = effective_decimal is not None and is_disbursed
                if counted:
                    valid_decimals.append(effective_decimal)  # type: ignore[arg-type]

                slip = slip_by_funding.get(fid)
                # 坏项（金额不可解析且尚无核准更正）→ 开立待核联
                if not parsed["parseable"] and effective_corr is None and is_disbursed and slip is None:
                    slip = self._open_slip(row, parsed)
                    self.slips.append(slip)
                    slip_by_funding[fid] = slip

                item = {
                    "funding_id": fid,
                    "资金编号": row.get("资金编号"),
                    "资金来源": row.get("资金来源"),
                    "使用项目": row.get("使用项目"),
                    "拨付日期": row.get("拨付日期"),
                    "status": row.get("status"),
                    "raw_amount": raw_amount,
                    "raw_text": parsed["text"],
                    "parseable": parsed["parseable"],
                    "parse_reason": parsed["reason"],
                    "face_hint_wan": parsed["face_hint_wan"],
                    "amount_wan": parsed["value_wan"],
                    "amount_decimal": parsed["amount_decimal"],
                    "effective_amount_wan": effective_wan,
                    "effective_amount_decimal": format_decimal(effective_decimal) if effective_decimal is not None else None,
                    "basis": basis,
                    "basis_no": basis_no,
                    "basis_credential": basis_credential,
                    "is_disbursed": is_disbursed,
                    "counted_in_valid_total": counted,
                    "slip_id": int(slip["id"]) if slip is not None else None,
                    "slip_status": slip.get("status") if slip is not None else None,
                    "latest_correction_id": int(latest_corr["id"]) if latest_corr else None,
                    "latest_correction_status": latest_corr.get("status") if latest_corr else None,
                }
                items.append(item)

            # 刷新范围内待核联状态（更正流转驱动）
            scoped_slips = [
                self._slip_view(s) for s in self.slips
                if int(s.get("funding_id", -1)) in set(scope_ids_resolved)
            ]
            for slip_view in scoped_slips:
                slip = next(s for s in self.slips if int(s["id"]) == slip_view["id"])
                self._refresh_slip_status(slip)

            open_slips = [v for v in scoped_slips if v.get("open")]
            pending_proposed = [
                Decimal(str(v["pending_amount_wan"]))
                for v in open_slips
                if v.get("pending_amount_wan") is not None
            ]
            valid_total = sum_amounts_wan([format_decimal(d) for d in valid_decimals])

            checks_for_scope = [
                c for c in self.checks if c.get("scope_key") == scope_key
            ]
            checks_for_scope.sort(key=lambda c: int(c.get("version", 0)))

            result: dict[str, Any] = {
                "scope": {
                    "scope_key": scope_key,
                    "name": "全部拨付记录" if scope_key == "all" else f"指定 {len(scope_ids_resolved)} 笔拨付的核对范围",
                    "funding_ids": scope_ids_resolved,
                    "missing_ids": missing,
                    "report_id": report_id,
                },
                "currency_unit": "万元",
                "generated_at": _now(),
                "counts": {
                    "funding": len(rows),
                    "disbursed": sum(1 for r in rows if r.get("status") in DISBURSED_STATUSES),
                    "valid_vouchers": sum(1 for i in items if i["counted_in_valid_total"]),
                    "slips": len(scoped_slips),
                    "open_slips": len(open_slips),
                },
                "valid_total_wan": valid_total,
                "valid_total_text": format_decimal(sum(valid_decimals, Decimal("0"))) if valid_decimals else "0",
                "pending_proposed_total_wan": sum_amounts_wan(
                    [format_decimal(d) for d in pending_proposed]
                ) if pending_proposed else None,
                "items": items,
                "slips": scoped_slips,
                "pending": [self._pending_snapshot(v) for v in open_slips],
                "pending_items": [self._pending_snapshot(v) for v in open_slips],
                "open_slip_count": len(open_slips),
                "pending_count": len(open_slips),
                "check_versions": [self._check_summary(c) for c in checks_for_scope],
                "latest_check": self._check_summary(checks_for_scope[-1]) if checks_for_scope else None,
                "fingerprint": self._fingerprint(items),
            }
            return result

    # ------------------------------------------------------------- 待核联

    def _open_slip(self, row: dict[str, Any], parsed: dict[str, Any]) -> dict[str, Any]:
        slip_id = _next_id("_funding_slip")
        reason = parsed["reason"] or f"拨付金额「{row.get('拨付金额')}」无法解析"
        slip = {
            "id": slip_id,
            "slip_no": f"DH-2026-{slip_id:04d}",
            "kind": SLIP_KIND,
            "status": SLIP_OPEN_PENDING,
            "open": True,
            "funding_id": int(row.get("id", 0)),
            "voucher_no": row.get("资金编号"),
            "voucher_source": row.get("资金来源"),
            "project": row.get("使用项目"),
            "original_raw_amount": parsed["text"],
            "original_amount_hint_wan": parsed["face_hint_wan"],
            "original_reason": reason,
            "exception_type": "AMOUNT_UNPARSEABLE",
            "first_found_at": _now(),
            "resolved_at": None,
            "resolved": False,
            "history": [
                {"at": _now(), "action": "待核联开立", "actor": "拨付汇总",
                 "detail": f"年度报告/资金复核汇总发现坏项：{reason}"}
            ],
            "check_observations": [],
        }
        return slip

    def _refresh_slip_status(self, slip: dict[str, Any]) -> None:
        corrs = self._corrections_for(slip_id=int(slip["id"]))
        latest = corrs[-1] if corrs else None
        if latest is None:
            if not slip.get("resolved"):
                slip["status"] = SLIP_OPEN_PENDING
                slip["open"] = True
            return
        if latest.get("status") == CORRECTION_PENDING:
            # 状态标签只做派生；提交/核准等事件的历史由对应动作显式记录，避免重复时间线
            slip["status"] = SLIP_CORRECTION_PENDING
            slip["open"] = True
        elif latest.get("status") == CORRECTION_REJECTED:
            slip["status"] = SLIP_REJECTED
            slip["open"] = True
        elif latest.get("status") == CORRECTION_APPROVED:
            if slip.get("resolved"):
                slip["status"] = SLIP_RESOLVED
                slip["open"] = False
            else:
                slip["status"] = SLIP_CORRECTION_APPROVED
                slip["open"] = True

    @staticmethod
    def _add_history(slip: dict[str, Any], action: str, actor: str, detail: str) -> None:
        slip.setdefault("history", []).append(
            {"at": _now(), "action": action, "actor": actor, "detail": detail}
        )

    def _pending_snapshot(self, slip_view: dict[str, Any]) -> dict[str, Any]:
        latest = slip_view.get("latest_correction") or {}
        return {
            "slip_id": slip_view["id"],
            "slip_no": slip_view["slip_no"],
            "funding_id": slip_view["funding_id"],
            "voucher_no": slip_view.get("voucher_no"),
            "original_raw_amount": slip_view.get("original_raw_amount"),
            "original_reason": slip_view.get("original_reason"),
            "status": slip_view.get("status"),
            "proposed_amount_wan": latest.get("amount_wan") if latest.get("status") == CORRECTION_PENDING else None,
            "correction_no": latest.get("correction_no"),
            "correction_status": latest.get("status"),
        }

    # ------------------------------------------------------------- 更正凭据

    def submit_correction(
        self,
        *,
        slip_id: int | None = None,
        funding_id: int | None = None,
        correction_no: str | None = None,
        amount: Any = None,
        credential: str | None = None,
        submitter: str | None = "财务",
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, bool, str]:
        """提交更正。返回 (correction, slip, duplicated, message)。

        同号（correction_no 相同）重复提交只返回原记录，不新增、不叠加。
        """
        with self._lock:
            parsed = parse_amount(amount)
            if not parsed["parseable"] or parsed["value_wan"] is None or parsed["value_wan"] <= 0:
                return None, None, False, (
                    f"更正金额必须是可核准的小数金额（万元，如 12.01）；收到：{amount!r}。"
                    f"{parsed['reason'] or ''}"
                )

            slip = None
            if slip_id is not None:
                slip = next((s for s in self.slips if int(s["id"]) == int(slip_id)), None)
                if slip is None:
                    return None, None, False, f"拨付差错待核联 {slip_id} 不存在"
                funding_id = int(slip["funding_id"])
            elif funding_id is not None:
                funding = store.find("funding", int(funding_id))
                if funding is None:
                    return None, None, False, f"资金单 {funding_id} 不存在"
                slip = next((s for s in self.slips if int(s.get("funding_id", -1)) == int(funding_id)), None)
                if slip is None:
                    # 允许资金使用直接对坏凭证补正：先按原金额解析结果开立待核联
                    probe = parse_amount(funding.get("拨付金额"))
                    slip = self._open_slip(funding, probe if not probe["parseable"] else {
                        "text": str(funding.get("拨付金额")),
                        "reason": f"拨付金额「{funding.get('拨付金额')}」需凭更正凭据核定",
                        "face_hint_wan": probe.get("face_hint_wan"),
                    })
                    self.slips.append(slip)
            else:
                return None, None, False, "提交更正必须指定待核联 slip_id 或资金单 funding_id"

            funding_id = int(slip["funding_id"])
            no = (correction_no or "").strip() or None

            # 同号去重：更正凭据编号全局唯一
            if no:
                existing = next((c for c in self.corrections if c.get("correction_no") == no), None)
                if existing is not None:
                    existing_slip = next(
                        (s for s in self.slips if int(s["id"]) == int(existing["slip_id"])), None
                    )
                    return existing, existing_slip, True, (
                        f"同号更正凭据「{no}」已提交并登记（更正记录 {existing['correction_no']}），"
                        "重复提交只记一次，不重复叠加"
                    )

            # 无编号时按 同凭证+同小数金额+同凭据说明 去重，防止连点重复提交
            amount_decimal = parsed["amount_decimal"]
            credential_key = (credential or "").strip()
            for c in self._corrections_for(funding_id=funding_id):
                if (
                    c.get("amount_decimal") == amount_decimal
                    and (c.get("credential") or "").strip() == credential_key
                    and c.get("status") != CORRECTION_REJECTED
                ):
                    return c, slip, True, (
                        f"相同更正（{amount_decimal} 万元）已登记为 {c['correction_no']}，重复提交只记一次"
                    )

            cid = _next_id("_funding_correction")
            correction = {
                "id": cid,
                "correction_no": no or f"GZ-2026-{cid:04d}",
                "slip_id": int(slip["id"]),
                "funding_id": funding_id,
                "voucher_no": slip.get("voucher_no"),
                "amount_wan": parsed["value_wan"],
                "amount_decimal": amount_decimal,
                "raw_amount": str(amount),
                "unit": parsed["unit"] or "万元",
                "credential": credential or remark or "财务更正凭据",
                "submitter": submitter or "财务",
                "status": CORRECTION_PENDING,
                "submitted_at": _now(),
                "approved_at": None,
                "approver": None,
                "approval_remark": None,
                "remark": remark,
            }
            self.corrections.append(correction)

            # 新更正到达：待核联回到在办状态（即便此前已核准待重送，也以最新更正为准）
            slip["resolved"] = False
            slip["resolved_at"] = None
            self._add_history(
                slip, "提交更正", correction["submitter"],
                f"就原凭证 {slip.get('voucher_no')} 提交更正 {correction['correction_no']}："
                f"原登记「{slip.get('original_raw_amount')}」→ 更正 {amount_decimal} 万元"
                f"（凭据：{correction['credential']}），尚未核准",
            )
            self._refresh_slip_status(slip)
            return correction, slip, False, (
                f"更正 {correction['correction_no']} 已登记（{amount_decimal} 万元），等待资金复核核准；"
                "核准前不计入拨付合计"
            )

    def approve_correction(
        self,
        correction_id: int,
        *,
        approver: str | None = "资金复核",
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
        with self._lock:
            correction = next((c for c in self.corrections if int(c["id"]) == int(correction_id)), None)
            if correction is None:
                return None, None, f"更正记录 {correction_id} 不存在"
            slip = next((s for s in self.slips if int(s["id"]) == int(correction["slip_id"])), None)
            if correction.get("status") == CORRECTION_APPROVED:
                return correction, slip, f"更正 {correction['correction_no']} 已核准，无需重复核准"
            if correction.get("status") == CORRECTION_REJECTED:
                return correction, slip, "该更正已驳回，不能核准；请财务重新提交"
            correction["status"] = CORRECTION_APPROVED
            correction["approved_at"] = _now()
            correction["approver"] = approver or "资金复核"
            correction["approval_remark"] = remark
            if slip is not None:
                self._add_history(
                    slip, "更正核准", correction["approver"],
                    f"更正 {correction['correction_no']}（{correction['amount_decimal']} 万元）已核准，"
                    "可重送拨付汇总；核准金额将替代原坏凭证口径计入合计",
                )
                self._refresh_slip_status(slip)
            return correction, slip, (
                f"更正 {correction['correction_no']} 已核准（{correction['amount_decimal']} 万元）；"
                "重送核对后拨付合计将采用该小数金额"
            )

    def reject_correction(
        self,
        correction_id: int,
        *,
        approver: str | None = "资金复核",
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        with self._lock:
            correction = next((c for c in self.corrections if int(c["id"]) == int(correction_id)), None)
            if correction is None:
                return None, f"更正记录 {correction_id} 不存在"
            correction["status"] = CORRECTION_REJECTED
            correction["approved_at"] = _now()
            correction["approver"] = approver or "资金复核"
            correction["approval_remark"] = remark or "更正凭据不符，退回补正"
            slip = next((s for s in self.slips if int(s["id"]) == int(correction["slip_id"])), None)
            if slip is not None:
                self._add_history(slip, "更正驳回", correction["approver"], correction["approval_remark"])
                self._refresh_slip_status(slip)
            return correction, f"更正 {correction['correction_no']} 已驳回"

    # ------------------------------------------------------------- 核对版本

    def _check_summary(self, check: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": check["id"],
            "check_no": check["check_no"],
            "version": check["version"],
            "kind": check["kind"],
            "archive_key": check.get("archive_key"),
            "scope_key": check.get("scope_key"),
            "report_id": check.get("report_id"),
            "volume_id": check.get("volume_id"),
            "created_at": check["created_at"],
            "actor": check.get("actor"),
            "note": check.get("note"),
            "scope_name": check.get("scope_name"),
            "funding_ids": check.get("funding_ids", []),
            "valid_total_wan": check["valid_total_wan"],
            "valid_total_text": check.get("valid_total_text"),
            "valid_count": check.get("valid_count"),
            "pending_count": check.get("pending_count"),
            "pending": check.get("pending", []),
            "adopted": check.get("adopted", []),
        }

    def archive_check(
        self,
        result: dict[str, Any],
        *,
        kind: str,
        archive_key: str,
        actor: str = "编制组",
        note: str | None = None,
        report_id: int | None = None,
        volume_id: int | None = None,
    ) -> dict[str, Any]:
        """把一次核对结果固化为不可变版本，并驱动待核联观察记录/销项。"""
        with self._lock:
            scope_key = result["scope"]["scope_key"]
            prior_versions = [c for c in self.checks if c.get("scope_key") == scope_key]
            version = max((int(c.get("version", 0)) for c in prior_versions), default=0) + 1
            check_id = _next_id("_funding_check")

            adopted = [
                {
                    "funding_id": i["funding_id"],
                    "voucher_no": i.get("资金编号"),
                    "amount_wan": i["effective_amount_wan"],
                    "amount_decimal": i.get("effective_amount_decimal"),
                    "basis": i["basis"],
                    "credential_no": i.get("basis_no"),
                    "credential": i.get("basis_credential"),
                }
                for i in result["items"]
                if i["counted_in_valid_total"]
            ]
            check = {
                "id": check_id,
                "check_no": f"HC-2026-{check_id:04d}",
                "version": version,
                "kind": kind,
                "archive_key": archive_key,
                "scope_key": scope_key,
                "report_id": report_id if report_id is not None else result["scope"].get("report_id"),
                "volume_id": volume_id,
                "created_at": _now(),
                "actor": actor,
                "note": note,
                "scope_name": result["scope"]["name"],
                "funding_ids": list(result["scope"]["funding_ids"]),
                "valid_total_wan": result["valid_total_wan"],
                "valid_total_text": result["valid_total_text"],
                "valid_count": result["counts"]["valid_vouchers"],
                "pending_count": result["counts"]["open_slips"],
                "pending": [dict(p) for p in result["pending"]],
                "adopted": adopted,
                "fingerprint": result["fingerprint"],
            }
            self.checks.append(check)

            # 记录每张待核联在本次旧核对中的当时有效合计与异常原因（原因本身永久保留在联上）
            for slip_view in result["slips"]:
                slip = next((s for s in self.slips if int(s["id"]) == int(slip_view["id"])), None)
                if slip is None:
                    continue
                slip.setdefault("check_observations", []).append({
                    "check_id": check_id,
                    "check_no": check["check_no"],
                    "version": version,
                    "at": check["created_at"],
                    "valid_total_wan": result["valid_total_wan"],
                    "reason": slip.get("original_reason"),
                })
                # 核准更正已随本次核对进入合计 → 坏项办结留痕（待核联仍保留可查）
                if slip.get("status") == SLIP_CORRECTION_APPROVED:
                    slip["resolved"] = True
                    slip["resolved_at"] = check["created_at"]
                    slip["status"] = SLIP_RESOLVED
                    slip["open"] = False
                    self._add_history(
                        slip, "重送核对通过", actor,
                        f"核对版本 {check['check_no']}（v{version}）采用核准更正，"
                        f"范围内可核合计 {result['valid_total_text']} 万元；原异常原因保留备查",
                    )
            return check

    def ensure_archived(
        self,
        result: dict[str, Any],
        *,
        archive_key: str,
        kind: str = "report_summary",
        actor: str = "年度报告汇总",
    ) -> tuple[dict[str, Any], bool]:
        """同一取数状态不重复留版本；状态变化（更正到达/核准）才生成新版本。"""
        latest = next(
            (c for c in sorted(self.checks, key=lambda c: int(c["id"]), reverse=True)
             if c.get("archive_key") == archive_key),
            None,
        )
        if latest is not None and latest.get("fingerprint") == result["fingerprint"]:
            return latest, False
        check = self.archive_check(result, kind=kind, archive_key=archive_key, actor=actor)
        return check, True

    def _attach_versions(self, result: dict[str, Any], latest_check: dict[str, Any] | None) -> dict[str, Any]:
        scope_key = result["scope"]["scope_key"]
        result["latest_check"] = self._check_summary(latest_check) if latest_check is not None else result.get("latest_check")
        result["check_versions"] = [
            self._check_summary(c) for c in sorted(
                (c for c in self.checks if c.get("scope_key") == scope_key),
                key=lambda c: int(c["version"]),
            )
        ]
        return result

    def run_check(
        self,
        *,
        scope_ids: list[int] | None = None,
        report_id: int | None = None,
        kind: str = "manual_check",
        note: str | None = None,
        actor: str = "编制组",
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        result = self.reconcile(scope_ids=scope_ids, report_id=report_id)
        scope_key = result["scope"]["scope_key"]
        check = self.archive_check(
            result, kind=kind, archive_key=f"{kind}:{scope_key}", actor=actor,
            note=note, report_id=report_id,
        )
        # 归档可能已把「核准更正随核对计入」的待核联办结；重新取一份当前态返回
        fresh = self.reconcile(scope_ids=scope_ids, report_id=report_id)
        self._attach_versions(fresh, check)
        return check, fresh

    def report_block(self, report: dict[str, Any]) -> dict[str, Any]:
        """年度报告汇总使用的「同一份拨付汇总」：修复后的安全聚合 + 待核联 + 旧版本。"""
        scope_ids = _num_list(report.get("funding_scope_ids"))
        result = self.reconcile(scope_ids=scope_ids, report_id=int(report["id"]))
        check, _created = self.ensure_archived(
            result, archive_key=f"report:{report['id']}", kind="report_summary",
            actor="年度报告汇总",
        )
        fresh = self.reconcile(scope_ids=scope_ids, report_id=int(report["id"]))
        self._attach_versions(fresh, check)
        # 兼容旧汇总契约字段：total/allocated 保留；旧的 pending 是「pending 标记条数」，
        # 新口径下 pending 为待核联列表、open_slip_count 为其张数，旧计数另存 pending_flags。
        fresh["total"] = fresh["counts"]["funding"]
        fresh["allocated"] = fresh["valid_total_wan"]
        fresh["pending_flags"] = sum(1 for r in store.rows("funding") if r.get("pending"))
        fresh["pending_count"] = fresh["open_slip_count"]
        fresh["slip_count"] = fresh["counts"]["slips"]
        return fresh

    def recheck_report(
        self, report_id: int, *, actor: str = "编制组", note: str | None = None
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
        report = store.find("report", report_id)
        if report is None:
            return None, None, f"报告 {report_id} 不存在"
        scope_ids = _num_list(report.get("funding_scope_ids"))
        result = self.reconcile(scope_ids=scope_ids, report_id=report_id)
        check = self.archive_check(
            result, kind="report_recheck", archive_key=f"report:{report_id}",
            actor=actor, note=note or "更正通过后重送拨付汇总核对", report_id=report_id,
        )
        fresh = self.reconcile(scope_ids=scope_ids, report_id=report_id)
        self._attach_versions(fresh, check)
        message = (
            f"报告「{report.get('报告年份')}」已重送核对：可核合计 {fresh['valid_total_text']} 万元，"
            f"待核联 {fresh['open_slip_count']} 张；原异常原因与历次有效合计在核对版本中保留"
        )
        return check, fresh, message

    def build_publish_basis(self, report: dict[str, Any], *, actor: str = "编制员") -> dict[str, Any]:
        """报告审定发布时固化「实际采用的拨付凭证与更正凭据」。"""
        scope_ids = _num_list(report.get("funding_scope_ids"))
        result = self.reconcile(scope_ids=scope_ids, report_id=int(report["id"]))
        check = self.archive_check(
            result, kind="report_publish", archive_key=f"report:{report['id']}:publish",
            actor=actor, note="年度报告审定发布，固化拨付采用依据", report_id=int(report["id"]),
        )
        return {
            "check_id": check["id"],
            "check_no": check["check_no"],
            "version": check["version"],
            "published_at": check["created_at"],
            "publisher": actor,
            "scope": result["scope"]["name"],
            "valid_total_wan": result["valid_total_wan"],
            "valid_total_text": result["valid_total_text"],
            "adopted_vouchers": check["adopted"],
            "pending_at_publish": check["pending"],
            "pending_count": check["pending_count"],
        }

    # ------------------------------------------------------------- 资金分卷

    def preview_volume(
        self, *, title: str | None = None, scope_ids: list[int] | None = None
    ) -> dict[str, Any]:
        result = self.reconcile(scope_ids=scope_ids)
        coverage = [
            {
                "funding_id": i["funding_id"],
                "voucher_no": i.get("资金编号"),
                "资金来源": i.get("资金来源"),
                "使用项目": i.get("使用项目"),
                "amount_wan": i["effective_amount_wan"],
                "amount_decimal": i.get("effective_amount_decimal"),
                "basis": i["basis"],
                "basis_no": i.get("basis_no"),
                "status": i.get("status"),
            }
            for i in result["items"] if i["counted_in_valid_total"]
        ]
        # 排除项 = 范围内没有可核准金额（不可解析且无核准更正）的坏凭证待核联；
        # 已被核准更正覆盖的凭证进入 coverage，不会同时出现在排除清单。
        counted_ids = {i["funding_id"] for i in result["items"] if i["counted_in_valid_total"]}
        excluded = [
            self._pending_snapshot(v)
            for v in result["slips"]
            if v.get("open") and int(v["funding_id"]) not in counted_ids
        ]
        return {
            "title": title or "本期资金分卷",
            "scope": result["scope"],
            "currency_unit": "万元",
            "covered": coverage,
            "covered_total_wan": result["valid_total_wan"],
            "covered_total_text": result["valid_total_text"],
            "excluded_pending": excluded,
            "excluded_count": len(excluded),
            "can_sign_partial": True,
            "message": (
                f"可先签发仅覆盖已核凭证的分卷：覆盖 {len(coverage)} 笔、合计 "
                f"{result['valid_total_text']} 万元；{len(excluded)} 张坏项待核联不按 0 元计入，"
                "继续在资金使用留待补正"
            ),
            "fingerprint": result["fingerprint"],
        }

    def create_volume(
        self,
        *,
        title: str | None = None,
        scope_ids: list[int] | None = None,
        signer: str = "编制组",
        remark: str | None = None,
        sign: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            preview = self.preview_volume(title=title, scope_ids=scope_ids)
            vid = _next_id("_funding_volume")
            volume: dict[str, Any] = {
                "id": vid,
                "volume_no": f"FQ-2026-{vid:04d}",
                "title": preview["title"],
                "status": "已审定签发" if sign else "草稿",
                "signer": signer,
                "created_at": _now(),
                "signed_at": _now() if sign else None,
                "scope": preview["scope"],
                "scope_ids": preview["scope"]["funding_ids"],
                "currency_unit": "万元",
                "covered_total_wan": preview["covered_total_wan"],
                "covered_total_text": preview["covered_total_text"],
                "covered_count": len(preview["covered"]),
                "covered": preview["covered"],
                "excluded_count": preview["excluded_count"],
                "excluded_pending": preview["excluded_pending"],
                "snapshot_id": None,
                "check_no": None,
                "check_version": None,
                "remark": remark,
                "history": [
                    {"at": _now(), "action": "分卷编制", "actor": signer,
                     "detail": f"按核对范围 {preview['scope']['name']} 编制，预检覆盖 "
                               f"{len(preview['covered'])} 笔/{preview['covered_total_text']} 万元，"
                               f"排除待核坏项 {preview['excluded_count']} 张"}
                ],
            }
            self.volumes.append(volume)
            if sign:
                self._sign_volume_locked(volume, signer=signer, remark=remark)
            return volume

    def _sign_volume_locked(self, volume: dict[str, Any], *, signer: str, remark: str | None) -> dict[str, Any]:
        result = self.reconcile(scope_ids=list(volume.get("scope_ids") or []))
        check = self.archive_check(
            result, kind="volume_sign", archive_key=f"volume:{volume['id']}",
            actor=signer, note=remark or "编制组分卷审定签发", volume_id=int(volume["id"]),
        )
        # 以签发瞬间的取数版本固定分卷内容（后续更正不回改已签分卷）
        volume["status"] = "已审定签发"
        volume["signer"] = signer
        volume["signed_at"] = _now()
        volume["snapshot_id"] = check["id"]
        volume["check_no"] = check["check_no"]
        volume["check_version"] = check["version"]
        volume["covered_total_wan"] = check["valid_total_wan"]
        volume["covered_total_text"] = check["valid_total_text"]
        volume["covered_count"] = len(check["adopted"])
        volume["covered"] = [
            {
                "funding_id": a["funding_id"],
                "voucher_no": a["voucher_no"],
                "amount_wan": a["amount_wan"],
                "amount_decimal": a["amount_decimal"],
                "basis": a["basis"],
                "basis_no": a["credential_no"],
            }
            for a in check["adopted"]
        ]
        excluded = [
            p for p in check["pending"]
            if int(p.get("funding_id", -1)) not in {a["funding_id"] for a in check["adopted"]}
        ]
        volume["excluded_count"] = len(excluded)
        volume["excluded_pending"] = excluded
        volume.setdefault("history", []).append({
            "at": volume["signed_at"], "action": "分卷审定签发", "actor": signer,
            "detail": f"固定取数版本 {check['check_no']}（v{check['version']}）：覆盖 "
                      f"{volume['covered_count']} 笔、合计 {check['valid_total_text']} 万元；"
                      f"待核坏项 {len(excluded)} 张排除在签发文卷之外并保留待核",
        })
        return volume

    def sign_volume(self, volume_id: int, *, signer: str = "编制组", remark: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            volume = next((v for v in self.volumes if int(v["id"]) == int(volume_id)), None)
            if volume is None:
                return None
            return self._sign_volume_locked(volume, signer=signer, remark=remark)

    def list_volumes(self) -> list[dict[str, Any]]:
        return sorted((dict(v) for v in self.volumes), key=lambda v: int(v.get("id", 0)), reverse=True)

    def get_volume(self, volume_id: int) -> dict[str, Any] | None:
        volume = next((v for v in self.volumes if int(v["id"]) == int(volume_id)), None)
        return dict(volume) if volume is not None else None


funding_reconcile = FundingReconcileService()
