"""拨付汇总修复与「拨付差错待核联」全流程回归测试。

场景（与任务描述一致）：
- 坏凭证：一笔手写「十二万元」的手工凭证已确认使用，金额无法按系统小数口径解析；
- 好凭证：一张 0.01 万元的独立凭证已核准；
- 核对范围只含这两笔已拨付款；
- 财务送来 12.01 万元更正（同号重复提交只记一次），未核准前先签仅覆盖已核凭证的分卷；
- 更正核准并重送后，最终核对 12.02 万元，原待核原因与旧有效合计保留；
- 报告发布时可见实际采用的拨付凭证与更正凭据。
"""
from __future__ import annotations

import copy
import uuid

import pytest
from fastapi.testclient import TestClient

from app.services.amounts import parse_amount
from app.store import store


@pytest.fixture(scope="module", autouse=True)
def _isolate_inmemory_store():
    """本模块会在共享内存仓库中构造完整场景；模块结束后还原仓库，避免污染同进程其他测试。"""
    snapshot = copy.deepcopy(store._tables)
    try:
        yield
    finally:
        store._tables.clear()
        store._tables.update(copy.deepcopy(snapshot))


@pytest.fixture
def scenario(client: TestClient) -> dict:
    """登记两笔已拨付款：无法解析的手写十二万元 + 0.01 万元独立凭证。"""
    tag = uuid.uuid4().hex[:8]

    resp = client.post(
        "/api/funding",
        json={
            "values": {
                "资金编号": f"FUND-HAND-{tag}",
                "资金来源": "手工凭证（手写）",
                "拨付金额": "十二万元",
                "使用项目": "本期资金分卷",
                "拨付日期": "2026-12-01",
                "结余情况": "—",
                "资金状态": "已确认使用",
                "备注说明": "手工凭证写成十二万元，已确认使用",
            }
        },
    )
    assert resp.status_code == 200, resp.text
    bad_id = resp.json()["entry"]["id"]
    action = client.post(f"/api/funding/{bad_id}/actions", json={"action": "确认使用"})
    assert action.json()["ok"] is True, action.text

    resp = client.post(
        "/api/funding",
        json={
            "values": {
                "资金编号": f"FUND-INDEP-{tag}",
                "资金来源": "独立凭证",
                "拨付金额": 0.01,
                "使用项目": "项目当天对账",
                "拨付日期": "2026-12-01",
                "结余情况": "—",
                "资金状态": "已核准",
                "备注说明": "0.01万元独立凭证已核准",
            }
        },
    )
    assert resp.status_code == 200, resp.text
    good_id = resp.json()["entry"]["id"]
    action = client.post(f"/api/funding/{good_id}/actions", json={"action": "确认使用"})
    assert action.json()["ok"] is True, action.text

    return {"tag": tag, "bad_id": bad_id, "good_id": good_id, "ids": [bad_id, good_id]}


def _scoped_check(client: TestClient, ids: list[int], note: str = "核对") -> dict:
    resp = client.post("/api/funding/reconciliation/check", json={"scope_ids": ids, "note": note})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _open_slip(client: TestClient, funding_id: int) -> dict:
    resp = client.get("/api/funding/slips", params={"open_only": "true"})
    assert resp.status_code == 200
    slips = [s for s in resp.json()["slips"] if s["funding_id"] == funding_id]
    assert slips, f"未找到 funding_id={funding_id} 的待核联"
    return slips[0]


class TestAmountParser:
    def test_decimal_forms(self):
        assert parse_amount(0.01)["value_wan"] == pytest.approx(0.01)
        assert parse_amount("12.01")["parseable"] is True
        assert parse_amount("12.01万元")["amount_decimal"] == "12.01"
        assert parse_amount("120,100.00元")["value_wan"] == pytest.approx(12.01)
        assert parse_amount("12万元")["value_wan"] == pytest.approx(12.0)

    @pytest.mark.parametrize("raw", ["十二万元", "壹拾贰万元整", "十二万（手写）", "金额待补", "abc", "", None])
    def test_unparseable_routed_to_pending(self, raw):
        result = parse_amount(raw)
        assert result["parseable"] is False
        assert result["value_wan"] is None
        assert result["reason"]

    def test_chinese_face_hint_not_counted(self):
        result = parse_amount("十二万元")
        assert result["parseable"] is False
        assert result["face_hint_wan"] == pytest.approx(12.0)


class TestReportSummaryFix:
    def test_report_summary_survives_unparseable_and_reads_valid(self, client: TestClient, scenario: dict):
        """原始故障复现：含无法解析金额时，年度报告跨模块汇总不得 500，有效拨付仍可读。"""
        resp = client.get("/api/cross/report/1/summary")
        assert resp.status_code == 200, resp.text
        funding = resp.json()["summary"]["modules_summary"]["funding"]
        # 旧契约字段仍在且为正数（种子 150 + 80）
        assert funding["allocated"] > 0
        assert funding["total"] >= 5

        bad_item = next(i for i in funding["items"] if i["funding_id"] == scenario["bad_id"])
        assert bad_item["parseable"] is False
        assert bad_item["counted_in_valid_total"] is False
        assert bad_item["effective_amount_wan"] is None

        slip = next(s for s in funding["slips"] if s["funding_id"] == scenario["bad_id"])
        assert "十二万元" in slip["original_reason"]
        assert slip["slip_no"].startswith("DH-")

        good_item = next(i for i in funding["items"] if i["funding_id"] == scenario["good_id"])
        assert good_item["counted_in_valid_total"] is True
        assert good_item["effective_amount_wan"] == pytest.approx(0.01)

    def test_report_funding_endpoint_and_pending_slips(self, client: TestClient, scenario: dict):
        resp = client.get("/api/cross/report/1/funding")
        assert resp.status_code == 200
        assert resp.json()["funding"]["valid_total_wan"] >= 230  # 种子有效合计不受坏项影响

        resp = client.get("/api/cross/report/1/pending-slips")
        assert resp.status_code == 200
        assert any(p["funding_id"] == scenario["bad_id"] for p in resp.json()["pending_slips"])


class TestTwoVoucherScopeReproduction:
    def test_scope_check_valid_total_is_0_01_with_bad_slip(self, client: TestClient, scenario: dict):
        body = _scoped_check(client, scenario["ids"], note="只含两笔已拨付款的核对范围")
        rec = body["reconciliation"]
        assert rec["valid_total_wan"] == pytest.approx(0.01)
        assert rec["valid_total_text"] == "0.01"
        assert rec["counts"]["valid_vouchers"] == 1
        assert rec["open_slip_count"] == 1

        slip = rec["slips"][0]
        assert slip["funding_id"] == scenario["bad_id"]
        assert slip["status"] == "待更正"
        assert "十二万元" in slip["original_reason"]

        by_id = {i["funding_id"]: i for i in rec["items"]}
        assert by_id[scenario["bad_id"]]["effective_amount_wan"] is None
        assert by_id[scenario["good_id"]]["effective_amount_wan"] == pytest.approx(0.01)

        # 核对版本已留档，保留当时有效合计与异常原因
        assert rec["check_versions"][-1]["valid_total_wan"] == pytest.approx(0.01)
        assert rec["check_versions"][-1]["pending"][0]["original_reason"]


class TestCorrectionIdempotency:
    def test_same_number_duplicate_submitted_once(self, client: TestClient, scenario: dict):
        _scoped_check(client, scenario["ids"])
        slip = _open_slip(client, scenario["bad_id"])
        sid = slip["id"]
        no = f"GZ-SAME-{scenario['tag']}"

        payload = {
            "correction_no": no,
            "amount": "12.01万元",
            "credential": "财务12.01万元更正凭据",
            "submitter": "财务",
        }
        r1 = client.post(f"/api/funding/slips/{sid}/corrections", json=payload)
        assert r1.status_code == 200, r1.text
        assert r1.json()["duplicate"] is False
        cid = r1.json()["correction"]["id"]
        assert r1.json()["correction"]["amount_decimal"] == "12.01"
        assert r1.json()["correction"]["status"] == "待核准"

        # 同号重复提交（金额以数值形式再发一次）
        payload2 = dict(payload, amount=12.01)
        r2 = client.post(f"/api/funding/slips/{sid}/corrections", json=payload2)
        assert r2.status_code == 200, r2.text
        assert r2.json()["duplicate"] is True
        assert r2.json()["correction"]["id"] == cid

        detail = client.get(f"/api/funding/slips/{sid}").json()["slip"]
        assert len(detail["corrections"]) == 1
        assert detail["latest_correction"]["correction_no"] == no
        assert detail["status"] == "更正待核准"

        # 未核准：合计仍只有 0.01，待核拟正金额单列 12.01
        rec = _scoped_check(client, scenario["ids"])["reconciliation"]
        assert rec["valid_total_wan"] == pytest.approx(0.01)
        assert rec["pending_proposed_total_wan"] == pytest.approx(12.01)

    def test_correction_requires_decimal_amount(self, client: TestClient, scenario: dict):
        _scoped_check(client, scenario["ids"])
        slip = _open_slip(client, scenario["bad_id"])
        resp = client.post(
            f"/api/funding/slips/{slip['id']}/corrections",
            json={"correction_no": f"GZ-BAD-{scenario['tag']}", "amount": "十二万"},
        )
        assert resp.status_code == 400
        assert "小数金额" in resp.json()["detail"]


class TestPartialVolumeSigning:
    def test_sign_volume_covering_only_approved_voucher(self, client: TestClient, scenario: dict):
        # 更正已送到但尚未核准
        _scoped_check(client, scenario["ids"])
        slip = _open_slip(client, scenario["bad_id"])
        corr = client.post(
            f"/api/funding/slips/{slip['id']}/corrections",
            json={"correction_no": f"GZ-VOL-{scenario['tag']}", "amount": 12.01,
                  "credential": "财务更正凭据"},
        ).json()["correction"]

        preview = client.post(
            "/api/funding/volumes/preview",
            json={"scope_ids": scenario["ids"], "title": "2026年第1期资金分卷"},
        ).json()["preview"]
        assert preview["covered_total_wan"] == pytest.approx(0.01)
        assert [c["funding_id"] for c in preview["covered"]] == [scenario["good_id"]]
        assert preview["excluded_count"] == 1
        assert preview["excluded_pending"][0]["funding_id"] == scenario["bad_id"]

        created = client.post(
            "/api/funding/volumes",
            json={"scope_ids": scenario["ids"], "title": "2026年第1期资金分卷", "signer": "编制组"},
        )
        assert created.status_code == 200, created.text
        volume = created.json()["volume"]
        assert volume["status"] == "已审定签发"
        assert volume["covered_total_wan"] == pytest.approx(0.01)
        assert [c["funding_id"] for c in volume["covered"]] == [scenario["good_id"]]
        assert volume["covered"][0]["basis"] == "拨付凭证"
        assert volume["excluded_count"] == 1
        assert volume["excluded_pending"][0]["slip_no"] == slip["slip_no"]
        assert volume["snapshot_id"] is not None

        # 坏项无论如何仍在资金使用留待核（更正尚未核准）
        detail = client.get(f"/api/funding/slips/{slip['id']}").json()["slip"]
        assert detail["open"] is True
        assert detail["status"] == "更正待核准"
        assert detail["original_reason"]  # 原异常原因未丢

        # 已签分卷固定当时取数版本，不随后续流程改写
        got = client.get(f"/api/funding/volumes/{volume['id']}").json()["volume"]
        assert got["covered_total_wan"] == pytest.approx(0.01)
        assert got["check_no"] == volume["check_no"]

        # 核准更正但不重送：已签分卷仍是 0.01（两个取数版本在途）
        client.post(f"/api/funding/corrections/{corr['id']}/approve", json={"approver": "资金复核"})
        got2 = client.get(f"/api/funding/volumes/{volume['id']}").json()["volume"]
        assert got2["covered_total_wan"] == pytest.approx(0.01)


class TestApprovalResendFinalTotals:
    def test_approve_and_resend_final_12_02_with_original_reason(self, client: TestClient, scenario: dict):
        # 旧核对一：更正到达前，有效合计 0.01，记录原异常原因
        first = _scoped_check(client, scenario["ids"], note="坏项刚发现时的旧核对")
        v1 = first["reconciliation"]["check_versions"][0]
        assert v1["valid_total_wan"] == pytest.approx(0.01)
        assert v1["pending"][0]["original_reason"]
        assert "十二万元" in v1["pending"][0]["original_reason"]
        first_check_id = first["check"]["id"]

        slip = _open_slip(client, scenario["bad_id"])
        corr = client.post(
            f"/api/funding/slips/{slip['id']}/corrections",
            json={"correction_no": f"GZ-FINAL-{scenario['tag']}", "amount": "12.01",
                  "credential": "财务12.01万元更正凭据（原手工凭证补正）", "submitter": "财务"},
        ).json()["correction"]

        approved = client.post(
            f"/api/funding/corrections/{corr['id']}/approve",
            json={"approver": "资金复核", "remark": "更正凭据与原凭证核对一致，核准"},
        )
        assert approved.json()["ok"] is True

        # 更正通过并重送：新核对最终 12.02 = 12.01 更正 + 0.01 独立凭证
        second = _scoped_check(client, scenario["ids"], note="更正通过并重送")
        rec = second["reconciliation"]
        assert rec["valid_total_wan"] == pytest.approx(12.02)
        assert rec["valid_total_text"] == "12.02"
        assert rec["open_slip_count"] == 0

        adopted = {a["funding_id"]: a for a in second["check"]["adopted"]}
        assert adopted[scenario["bad_id"]]["amount_wan"] == pytest.approx(12.01)
        assert adopted[scenario["bad_id"]]["basis"] == "更正凭据"
        assert adopted[scenario["bad_id"]]["credential_no"] == corr["correction_no"]
        assert adopted[scenario["good_id"]]["amount_wan"] == pytest.approx(0.01)
        assert adopted[scenario["good_id"]]["basis"] == "拨付凭证"

        # 待核联原待核原因永久保留，且已办结留痕
        detail = client.get(f"/api/funding/slips/{slip['id']}").json()["slip"]
        assert "十二万元" in detail["original_reason"]
        assert detail["status"] == "已核正"
        assert detail["resolved"] is True
        actions = [h["action"] for h in detail["history"]]
        assert "待核联开立" in actions and "提交更正" in actions and "更正核准" in actions and "重送核对通过" in actions
        obs_versions = [(o["version"], o["valid_total_wan"]) for o in detail["check_observations"]]
        assert (1, 0.01) in obs_versions
        assert any(total == pytest.approx(12.02) for _, total in obs_versions)

        # 旧核对版本仍在，且当时有效合计/原因未被改写
        versions = rec["check_versions"]
        old = next(v for v in versions if v["id"] == first_check_id or v["version"] == 1)
        assert old["valid_total_wan"] == pytest.approx(0.01)
        assert "十二万元" in old["pending"][0]["original_reason"]
        newest = versions[-1]
        assert newest["valid_total_wan"] == pytest.approx(12.02)

    def test_scoped_report_recheck_endpoint(self, client: TestClient, scenario: dict):
        # 造一张只覆盖这两笔的年度报告（核对范围）
        report_id = max(int(r.get("id", 0)) for r in store.rows("report")) + 1
        store.rows("report").append({
            "id": report_id, "status": "待审核", "pending": True, "abnormal": False,
            "报告年份": "2026", "报告类型": "年度资金分卷核对报告",
            "报告内容": "本期资金分卷拨付核对", "编制单位": "编制组",
            "编制日期": "2026-12-01", "审定人员": "待指定", "报告状态": "编制中",
            "备注说明": "两笔已拨付款核对范围", "funding_scope_ids": scenario["ids"],
        })
        _scoped_check(client, scenario["ids"])
        slip = _open_slip(client, scenario["bad_id"])
        corr = client.post(
            f"/api/funding/slips/{slip['id']}/corrections",
            json={"correction_no": f"GZ-RPT-{scenario['tag']}", "amount": 12.01},
        ).json()["correction"]
        client.post(f"/api/funding/corrections/{corr['id']}/approve", json={})

        resp = client.post(f"/api/cross/report/{report_id}/recheck", json={"actor": "编制员"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["funding"]["valid_total_wan"] == pytest.approx(12.02)

        summary = client.get(f"/api/cross/report/{report_id}/summary").json()["summary"]
        assert summary["modules_summary"]["funding"]["valid_total_wan"] == pytest.approx(12.02)
        pending = client.get(f"/api/cross/report/{report_id}/pending-slips").json()
        assert pending["report_id"] == report_id


class TestPublishBasis:
    def test_publish_records_used_vouchers_and_credentials(self, client: TestClient, scenario: dict):
        report_id = max(int(r.get("id", 0)) for r in store.rows("report")) + 1
        store.rows("report").append({
            "id": report_id, "status": "已审定", "pending": False, "abnormal": False,
            "报告年份": "2026", "报告类型": "年度报告", "报告内容": "发布",
            "编制单位": "编制组", "编制日期": "2026-12-01", "审定人员": "赵建国",
            "报告状态": "待发布", "备注说明": "", "funding_scope_ids": scenario["ids"],
        })
        _scoped_check(client, scenario["ids"])
        slip = _open_slip(client, scenario["bad_id"])
        corr_no = f"GZ-PUB-{scenario['tag']}"
        corr = client.post(
            f"/api/funding/slips/{slip['id']}/corrections",
            json={"correction_no": corr_no, "amount": "12.01万元", "credential": "财务更正凭据原件"},
        ).json()["correction"]
        client.post(f"/api/funding/corrections/{corr['id']}/approve", json={"approver": "局长赵建国"})
        client.post(f"/api/cross/report/{report_id}/recheck", json={})

        pub = client.post(f"/api/report/{report_id}/actions", json={"action": "审定发布"})
        assert pub.status_code == 200, pub.text
        assert pub.json()["ok"] is True
        basis = pub.json()["entry"]["funding_publish_basis"]
        assert basis["valid_total_text"] == "12.02"
        nos = {a["credential_no"] for a in basis["adopted_vouchers"]}
        assert corr_no in nos
        assert scenario["good_id"] in {a["funding_id"] for a in basis["adopted_vouchers"]}

        detail = client.get(f"/api/report/{report_id}").json()
        assert detail["status"] == "已发布"
        assert detail["funding_publish_basis"]["check_no"].startswith("HC-")


class TestGenericActionSurface:
    def test_submit_correction_via_module_action(self, client: TestClient, scenario: dict):
        resp = client.post(
            f"/api/funding/{scenario['bad_id']}/actions",
            json={"action": "提交更正", "values": {
                "更正金额": "12.01", "更正编号": f"GZ-ACT-{scenario['tag']}",
                "更正凭据": "统一动作接口提交的更正凭据", "提交人": "财务",
            }},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["ok"] is True
        slip = _open_slip(client, scenario["bad_id"])
        assert slip["latest_correction"]["correction_no"] == f"GZ-ACT-{scenario['tag']}"
        assert slip["latest_correction"]["amount_decimal"] == "12.01"

    def test_health_still_reports_20_modules(self, client: TestClient):
        health = client.get("/api/health").json()
        assert health["modules"] == 20
        overview = client.get("/api/overview").json()
        assert len(overview["modules"]) == 20
