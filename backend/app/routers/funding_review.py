"""资金复核 / 拨付差错待核联 / 资金分卷 接口。

与年度报告汇总共用 ``FundingReconcileService`` 同一份拨付汇总：
- GET  /api/funding/reconciliation        拨付汇总（有效合计 + 待核联 + 旧核对版本）
- POST /api/funding/reconciliation/check   执行一次核对并留档（旧核对版本）
- GET  /api/funding/slips                 拨付差错待核联列表（资金复核入口）
- GET  /api/funding/slips/{id}            待核详情（原异常原因、更正与历史）
- POST /api/funding/slips/{id}/corrections 提交同号更正（重复只记一次）
- POST /api/funding/corrections            直接按资金单提交更正
- POST /api/funding/corrections/{id}/approve 核准更正
- POST /api/funding/corrections/{id}/reject  驳回更正
- GET  /api/funding/volumes               资金分卷列表
- POST /api/funding/volumes/preview       分卷签发预检（可覆盖凭证 vs 待核坏项）
- POST /api/funding/volumes               编制并签发仅覆盖已核凭证的分卷
- GET  /api/funding/volumes/{id}          分卷详情（固定的签发取数版本）
- POST /api/funding/volumes/{id}/sign     签发草稿分卷
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.services.funding_reconcile import funding_reconcile

router = APIRouter(prefix="/api/funding", tags=["资金复核与拨付待核"])


class ScopePayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    scope_ids: list[int] | str | None = None
    report_id: int | None = None
    note: str | None = None
    actor: str | None = "编制组"

    def scope_list(self) -> list[int] | None:
        from app.services.funding_reconcile import _num_list

        raw = self.scope_ids
        if raw is None:
            extra = self.model_extra or {}
            raw = extra.get("scopeIds") or extra.get("funding_ids")
        return _num_list(raw)


class CorrectionPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    correction_no: str | None = None
    amount: Any = None
    raw_amount: str | None = None
    credential: str | None = None
    submitter: str | None = "财务"
    remark: str | None = None
    funding_id: int | None = None

    def resolved(self) -> dict[str, Any]:
        extra = self.model_extra or {}

        def pick(*names: str) -> Any:
            for name in names:
                if name in self.model_fields_set:
                    return getattr(self, name)
                if name in extra and extra[name] is not None:
                    return extra[name]
            return None

        amount = self.amount
        if amount is None:
            amount = pick("更正金额", "金额", "amount_wan")
        no = self.correction_no or pick("更正编号", "同号", "correction_ref", "凭证编号")
        credential = self.credential or pick("更正凭据", "凭据说明", "credential_no")
        submitter = self.submitter or pick("提交人") or "财务"
        remark = self.remark or pick("备注", "说明")
        funding_id = self.funding_id or pick("资金单id", "fundingId")
        return {
            "correction_no": str(no).strip() if no else None,
            "amount": amount,
            "credential": str(credential).strip() if credential else None,
            "submitter": str(submitter),
            "remark": str(remark) if remark else None,
            "funding_id": int(funding_id) if funding_id is not None and str(funding_id) != "" else None,
        }


class ApprovalPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    approver: str | None = "资金复核"
    remark: str | None = None


class VolumePayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    title: str | None = None
    scope_ids: list[int] | str | None = None
    signer: str | None = "编制组"
    remark: str | None = None
    sign: bool = True

    def scope_list(self) -> list[int] | None:
        from app.services.funding_reconcile import _num_list

        raw = self.scope_ids
        if raw is None:
            extra = self.model_extra or {}
            raw = extra.get("scopeIds") or extra.get("funding_ids")
        return _num_list(raw)


@router.get("/reconciliation")
def get_reconciliation(report_id: int | None = None, scope_ids: str | None = None) -> dict:
    """拨付汇总：有效合计、待核联、待核金额与历史核对版本。"""
    from app.services.funding_reconcile import _num_list

    result = funding_reconcile.reconcile(scope_ids=_num_list(scope_ids), report_id=report_id)
    return {"ok": True, "message": "拨付汇总读取完成", "reconciliation": result}


@router.get("/reconcile")
def get_reconcile_alias(report_id: int | None = None, scope_ids: str | None = None) -> dict:
    """``/reconciliation`` 的短别名。"""
    return get_reconciliation(report_id=report_id, scope_ids=scope_ids)


@router.post("/reconciliation/check")
def run_reconciliation_check(payload: ScopePayload) -> dict:
    """执行一次核对并固化版本（旧核对保留当时异常原因及有效合计）。"""
    check, result = funding_reconcile.run_check(
        scope_ids=payload.scope_list(),
        report_id=payload.report_id,
        note=payload.note,
        actor=payload.actor or "编制组",
    )
    return {
        "ok": True,
        "message": f"核对版本 {check['check_no']} 已留档：可核合计 {check['valid_total_text']} 万元，"
                   f"待核联 {check['pending_count']} 张",
        "check": check,
        "reconciliation": result,
    }


@router.get("/slips")
def list_slips(status: str | None = None, open_only: bool = False) -> dict:
    """拨付差错待核联列表（资金复核入口）。"""
    slips = funding_reconcile.list_slips(status=status, open_only=open_only)
    return {"ok": True, "message": f"共 {len(slips)} 张拨付差错待核联", "slips": slips}


@router.get("/pending-slips")
def list_pending_slips_alias(status: str | None = None, open_only: bool = True) -> dict:
    return list_slips(status=status, open_only=open_only)


@router.get("/pending")
def list_pending_alias(status: str | None = None, open_only: bool = True) -> dict:
    """``/pending-slips`` 的简短别名：资金复核入口的待核联队列。"""
    return list_slips(status=status, open_only=open_only)


@router.get("/slips/{slip_id}")
def get_slip(slip_id: int) -> dict:
    slip = funding_reconcile.get_slip(slip_id)
    if slip is None:
        raise HTTPException(status_code=404, detail=f"拨付差错待核联 {slip_id} 不存在")
    return {"ok": True, "message": f"待核联 {slip['slip_no']}", "slip": slip}


@router.post("/slips/{slip_id}/corrections")
def submit_slip_correction(slip_id: int, payload: CorrectionPayload) -> dict:
    data = payload.resolved()
    correction, slip, duplicated, message = funding_reconcile.submit_correction(
        slip_id=slip_id,
        correction_no=data["correction_no"],
        amount=data["amount"],
        credential=data["credential"],
        submitter=data["submitter"],
        remark=data["remark"],
    )
    if correction is None:
        raise HTTPException(status_code=400, detail=message)
    return {
        "ok": True,
        "message": message,
        "duplicate": duplicated,
        "correction": correction,
        "slip": slip,
    }


@router.post("/corrections")
def submit_correction(payload: CorrectionPayload) -> dict:
    """不经过待核联路径、直接按资金单提交更正（资金使用入口）。"""
    data = payload.resolved()
    correction, slip, duplicated, message = funding_reconcile.submit_correction(
        funding_id=data["funding_id"],
        correction_no=data["correction_no"],
        amount=data["amount"],
        credential=data["credential"],
        submitter=data["submitter"],
        remark=data["remark"],
    )
    if correction is None:
        raise HTTPException(status_code=400, detail=message)
    return {
        "ok": True,
        "message": message,
        "duplicate": duplicated,
        "correction": correction,
        "slip": slip,
    }


@router.post("/corrections/{correction_id}/approve")
def approve_correction(correction_id: int, payload: ApprovalPayload | None = None) -> dict:
    payload = payload or ApprovalPayload()
    correction, slip, message = funding_reconcile.approve_correction(
        correction_id, approver=payload.approver, remark=payload.remark
    )
    if correction is None:
        raise HTTPException(status_code=404, detail=message)
    return {"ok": True, "message": message, "correction": correction, "slip": slip}


@router.post("/corrections/{correction_id}/reject")
def reject_correction(correction_id: int, payload: ApprovalPayload | None = None) -> dict:
    payload = payload or ApprovalPayload()
    correction, message = funding_reconcile.reject_correction(
        correction_id, approver=payload.approver, remark=payload.remark
    )
    if correction is None:
        raise HTTPException(status_code=404, detail=message)
    return {"ok": True, "message": message, "correction": correction}


@router.get("/volumes")
def list_volumes() -> dict:
    volumes = funding_reconcile.list_volumes()
    return {"ok": True, "message": f"共 {len(volumes)} 个资金分卷", "volumes": volumes}


@router.post("/volumes/preview")
def preview_volume(payload: VolumePayload) -> dict:
    preview = funding_reconcile.preview_volume(title=payload.title, scope_ids=payload.scope_list())
    return {"ok": True, "message": preview["message"], "preview": preview}


@router.post("/volumes")
def create_volume(payload: VolumePayload) -> dict:
    volume = funding_reconcile.create_volume(
        title=payload.title,
        scope_ids=payload.scope_list(),
        signer=payload.signer or "编制组",
        remark=payload.remark,
        sign=payload.sign,
    )
    return {
        "ok": True,
        "message": (
            f"资金分卷 {volume['volume_no']} 已{volume['status']}：覆盖 {volume['covered_count']} 笔、"
            f"{volume['covered_total_text']} 万元；{volume['excluded_count']} 张坏项待核联保留待核"
        ),
        "volume": volume,
    }


@router.get("/volumes/{volume_id}")
def get_volume(volume_id: int) -> dict:
    volume = funding_reconcile.get_volume(volume_id)
    if volume is None:
        raise HTTPException(status_code=404, detail=f"资金分卷 {volume_id} 不存在")
    return {"ok": True, "message": f"分卷 {volume['volume_no']}", "volume": volume}


@router.post("/volumes/{volume_id}/sign")
def sign_volume(volume_id: int, payload: VolumePayload | None = None) -> dict:
    payload = payload or VolumePayload()
    volume = funding_reconcile.sign_volume(
        volume_id, signer=payload.signer or "编制组", remark=payload.remark
    )
    if volume is None:
        raise HTTPException(status_code=404, detail=f"资金分卷 {volume_id} 不存在")
    return {"ok": True, "message": f"分卷 {volume['volume_no']} 已审定签发", "volume": volume}
