"""跨模块业务联动 API 路由。

提供模块间数据流查询与聚合端点，暴露真实业务联动数据给前端。
前缀：/api/cross
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services.cross_service import (
    camera_yielded_observations,
    cross_dashboard,
    disease_triggered_incidents,
    fire_prevention_routes,
    observation_driven_habitats,
    observation_linked_samples,
    report_cross_summary,
    route_illegal_clues,
    route_observations,
)
from app.services.funding_reconcile import funding_reconcile
from app.store import store

router = APIRouter(prefix="/api/cross", tags=["跨模块联动"])


class ReportRecheckPayload(BaseModel):
    actor: str | None = "编制组"
    note: str | None = None


@router.get("/route/{route_id}/observations")
def get_route_observations(route_id: int) -> dict:
    """查询指定巡护路线上报的物种观测记录。"""
    records, message = route_observations(route_id)
    return {"ok": True, "message": message, "route_id": route_id, "observations": records}


@router.get("/route/{route_id}/illegal-clues")
def get_route_illegal_clues(route_id: int) -> dict:
    """查询指定巡护路线上报的违法线索。"""
    records, message = route_illegal_clues(route_id)
    return {"ok": True, "message": message, "route_id": route_id, "illegal_clues": records}


@router.get("/observation/{observation_id}/habitats")
def get_observation_habitats(observation_id: int) -> dict:
    """查询由物种观测驱动的栖息地评估。"""
    records, message = observation_driven_habitats(observation_id)
    return {
        "ok": True,
        "message": message,
        "observation_id": observation_id,
        "habitat_records": records,
    }


@router.get("/observation/{observation_id}/samples")
def get_observation_samples(observation_id: int) -> dict:
    """查询物种观测关联的样本采集记录。"""
    records, message = observation_linked_samples(observation_id)
    return {
        "ok": True,
        "message": message,
        "observation_id": observation_id,
        "samples": records,
    }


@router.get("/camera/{camera_id}/observations")
def get_camera_observations(camera_id: int) -> dict:
    """查询红外相机数据回收产生的物种观测记录。"""
    records, message = camera_yielded_observations(camera_id)
    return {
        "ok": True,
        "message": message,
        "camera_id": camera_id,
        "observations": records,
    }


@router.get("/fire-prevention/{fire_id}/route")
def get_fire_prevention_route(fire_id: int) -> dict:
    """查询防火监测记录关联的巡护路线。"""
    route, message = fire_prevention_routes(fire_id)
    if route is None:
        raise HTTPException(status_code=404, detail=message)
    return {"ok": True, "message": message, "fire_id": fire_id, "route": route}


@router.get("/disease/{disease_id}/incidents")
def get_disease_incidents(disease_id: int) -> dict:
    """查询疫病监测触发的突发事件。"""
    records, message = disease_triggered_incidents(disease_id)
    return {
        "ok": True,
        "message": message,
        "disease_id": disease_id,
        "incidents": records,
    }


@router.get("/report/{report_id}/summary")
def get_report_summary(report_id: int) -> dict:
    """获取年度报告跨模块汇总数据。"""
    summary, message = report_cross_summary(report_id)
    if not summary:
        raise HTTPException(status_code=404, detail=message)
    return {"ok": True, "message": message, "report_id": report_id, "summary": summary}


@router.get("/report/{report_id}/funding")
def get_report_funding(report_id: int) -> dict:
    """年度报告汇总中的同一份拨付汇总：有效合计、待核联与旧核对版本。"""
    report = store.find("report", report_id)
    if report is None:
        raise HTTPException(status_code=404, detail=f"报告 {report_id} 不存在")
    block = funding_reconcile.report_block(report)
    return {
        "ok": True,
        "message": f"报告「{report.get('报告年份')}」拨付汇总：可核 {block['valid_total_text']} 万元，"
                   f"待核联 {block['open_slip_count']} 张",
        "report_id": report_id,
        "funding": block,
    }


@router.get("/report/{report_id}/pending-slips")
def get_report_pending_slips(report_id: int) -> dict:
    """读取原报告核对发现的拨付差错待核联（资金使用据此找到坏项）。"""
    report = store.find("report", report_id)
    if report is None:
        raise HTTPException(status_code=404, detail=f"报告 {report_id} 不存在")
    block = funding_reconcile.report_block(report)
    return {
        "ok": True,
        "message": f"报告 {report_id} 关联 {len(block['pending'])} 张待核联",
        "report_id": report_id,
        "pending_slips": block["pending"],
        "slips": block["slips"],
    }


@router.post("/report/{report_id}/recheck")
def recheck_report_funding(report_id: int, payload: ReportRecheckPayload | None = None) -> dict:
    """更正通过并重送后，重新核对年度报告拨付金额并留新版本。"""
    payload = payload or ReportRecheckPayload()
    check, result, message = funding_reconcile.recheck_report(
        report_id, actor=payload.actor or "编制组", note=payload.note
    )
    if check is None:
        raise HTTPException(status_code=404, detail=message)
    return {
        "ok": True,
        "message": message,
        "report_id": report_id,
        "check": check,
        "funding": result,
    }


@router.get("/dashboard")
def get_cross_dashboard() -> dict:
    """全局跨模块联动看板。"""
    dashboard = cross_dashboard()
    return {"ok": True, "dashboard": dashboard}