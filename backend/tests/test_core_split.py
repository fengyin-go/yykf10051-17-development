"""芯样批量分样（C11/C12 场景）验收测试。

覆盖任务描述中的全部关键不变量：
- 两根 100mm 芯样各安排 50 送检 + 50 留样，四个子样各有独立身份并回写材料取样清单；
- C11 送检子样已收后，同转运批次重复提交只保留原接收编号、不重复登记；
- C12 实测更正为 90mm 后两种用途同时报送，交接逐笔核验，两项合计不得超过 90；
- 先交接的用途足额，后交接的用途被容量拦截并可延后，留下待补采数量依据；
- 已收长度与待复核差额分别核对；通用材料取样“取样确认”动作走同一接收规则。
"""
from __future__ import annotations

import pytest

from app.services.material import MaterialService
from app.services.split import (
    STATE_DEFERRED,
    STATE_RECEIVED,
    USE_RETAIN,
    USE_TEST,
    split_service,
)
from app.store import store


BATCH = "YB-C11-C12-ACCEPT"


def four_lines(c12_measured: float = 100) -> list[dict]:
    return [
        {"芯样编号": "C11", "用途": USE_TEST, "需求长度": 50, "安排长度": 50, "实测长度": 100},
        {"芯样编号": "C11", "用途": USE_RETAIN, "需求长度": 50, "安排长度": 50, "实测长度": 100},
        {"芯样编号": "C12", "用途": USE_TEST, "需求长度": 50, "安排长度": 50, "实测长度": c12_measured},
        {"芯样编号": "C12", "用途": USE_RETAIN, "需求长度": 50, "安排长度": 50, "实测长度": c12_measured},
    ]


def submit_standard(batch_no: str = BATCH, c12_measured: float = 100) -> dict:
    return split_service.submit_batch({
        "批次号": batch_no,
        "提交人": "办事员",
        "试验室编号": "材料试验室",
        "items": four_lines(c12_measured),
    })


def sub(result: dict, core: str, use: str) -> dict:
    return next(s for s in result["subsamples"] if s["上游芯样编号"] == core and s["用途"] == use)


@pytest.fixture
def isolated_store(tmp_path):
    original = store.path
    db_path = tmp_path / "split_accept.sqlite3"
    store.switch_database(db_path)
    try:
        yield store
    finally:
        store.switch_database(original)


class TestSeedScenario:
    def test_c11_c12_seeded_with_plan_length_100(self, isolated_store):
        cores = {c["芯样编号"]: c for c in store.rows("core")}
        assert cores["C11"]["实测长度"] == 100
        assert cores["C12"]["实测长度"] == 100
        assert cores["C11"]["设计长度"] == 100
        # 20 个业务模块名单不含内部分样台账集合。
        assert len(store.module_names()) == 20
        assert "split_batch" not in store.module_names()
        overview = store.overview()
        assert all(m["name"] not in ("split_batch", "split_meta") for m in overview["modules"])


class TestBatchSplitRegistration:
    def test_four_independent_subsamples_written_to_material(self, isolated_store):
        result = submit_standard()
        assert result["ok"] is True
        assert result["created"] == 4
        assert result["replayed"] is False

        subs = result["subsamples"]
        assert len({s["id"] for s in subs}) == 4
        assert len({s["子样编号"] for s in subs}) == 4
        assert len({s["身份键"] for s in subs}) == 4
        # 编号可读且含上游芯样与用途代码，四个身份各自独立。
        numbers = {s["子样编号"] for s in subs}
        assert any("C11" in n and "KY" in n for n in numbers)
        assert any("C11" in n and "LY" in n for n in numbers)
        assert any("C12" in n and "KY" in n for n in numbers)
        assert any("C12" in n and "LY" in n for n in numbers)

        # 逐根回写到材料取样待收清单（material 集合），通用列表可查且带上游编号。
        material_rows = store.rows("material")
        sub_rows = [r for r in material_rows if r.get("记录类别") == "芯样子样"]
        assert len(sub_rows) == 4
        assert {r["上游芯样编号"] for r in sub_rows} == {"C11", "C12"}
        items, total = MaterialService().list_entries(page=1, size=200)
        assert total == 7  # 3 条示例材料 + 4 个子样
        listed = [r for r in items if r.get("记录类别") == "芯样子样"]
        assert len(listed) == 4
        assert all(r["取样编号"] == r["子样编号"] for r in listed)

        recon = {r["芯样编号"]: r for r in result["reconciliations"]}
        assert recon["C11"]["安排合计"] == 100
        assert recon["C11"]["实测长度"] == 100
        assert recon["C11"]["容量提示"] == "长度平衡"
        assert recon["C12"]["容量提示"] == "长度平衡"

        # 批次台账落库。
        batch = split_service.get_batch(BATCH)
        assert batch is not None
        assert batch["子样数"] == 4
        assert len(batch["事件"]) >= 1


class TestIdempotentResubmit:
    def test_duplicate_submit_keeps_receipt_number_and_no_extra_samples(self, isolated_store):
        first = submit_standard()
        c11_test = sub(first, "C11", USE_TEST)

        received = split_service.confirm_receipt(c11_test["id"], received=50, receiver="实验室王工")
        assert received["ok"] is True
        receipt_no = received["entry"]["接收编号"]
        assert receipt_no.startswith("JS")
        assert received["entry"]["子样状态"] == STATE_RECEIVED

        # 同一转运批次原样重复提交（办事员仍只提交原分样批次）。
        duplicate = submit_standard()
        assert duplicate["ok"] is True
        assert duplicate["replayed"] is True
        assert duplicate["created"] == 0
        assert duplicate["kept"] == 4

        again = sub(duplicate, "C11", USE_TEST)
        assert again["id"] == c11_test["id"]
        assert again["子样编号"] == c11_test["子样编号"]
        assert again["接收编号"] == receipt_no  # 原接收编号保留
        assert again["子样状态"] == STATE_RECEIVED

        # 实验室侧没有多登记一份子样。
        sub_rows = [r for r in store.rows("material") if r.get("记录类别") == "芯样子样"]
        assert len(sub_rows) == 4
        assert len(store.rows("split_batch")) == 1

        # 再次确认同一已收子样是幂等的，接收编号不变。
        repeat_receive = split_service.confirm_receipt(c11_test["id"])
        assert repeat_receive["ok"] is True
        assert repeat_receive["entry"]["接收编号"] == receipt_no

    def test_resubmit_after_c12_correction_keeps_all_identities(self, isolated_store):
        first = submit_standard(c12_measured=100)
        c11_test = sub(first, "C11", USE_TEST)
        split_service.confirm_receipt(c11_test["id"])
        before_numbers = {s["子样编号"] for s in first["subsamples"]}

        corrected = split_service.correct_core_length("C12", 90, remark="现场实测")
        assert corrected["ok"] is True
        assert store.find("core", 5)["实测长度"] == 90

        resubmit = submit_standard(c12_measured=90)
        assert resubmit["created"] == 0
        assert {s["子样编号"] for s in resubmit["subsamples"]} == before_numbers
        c12_recon = next(r for r in resubmit["reconciliations"] if r["芯样编号"] == "C12")
        assert c12_recon["实测长度"] == 90
        assert c12_recon["安排合计"] == 100
        assert c12_recon["容量提示"] == "计划合计超过实测长度"

        # 已受理的 C11 另一用途仍可正常确认，不受 C12 更正/重提影响。
        c11_retain = sub(resubmit, "C11", USE_RETAIN)
        confirm = split_service.confirm_receipt(c11_retain["id"])
        assert confirm["ok"] is True
        assert confirm["entry"]["接收编号"]


class TestC12CapacityAndDeferral:
    def _drive_c12(self, first_use: str):
        """C12=90，两用途各需 50；先办理 first_use 的交接，另一用途应被拦截并延后。"""
        result = submit_standard(c12_measured=90)
        c12_first = sub(result, "C12", first_use)
        other_use = USE_RETAIN if first_use == USE_TEST else USE_TEST
        c12_other = sub(result, "C12", other_use)

        handover_first = split_service.form_handover(c12_first["id"])
        assert handover_first["ok"] is True, handover_first.get("message")
        assert handover_first["entry"]["交接长度"] == 50
        assert handover_first["entry"]["交接回执号"].startswith("HJ")

        blocked = split_service.form_handover(c12_other["id"])
        assert blocked["ok"] is False
        assert blocked["details"]["code"] == "CAPACITY_EXCEEDED"
        assert blocked["details"]["实测长度"] == 90
        assert blocked["details"]["已交接合计"] == 50
        assert blocked["details"]["剩余可交接"] == 40
        # 被拦截的交接没有产生回执、没有占用长度。
        other_row = split_service.list_subsamples(core_no="C12")
        other_now = next(s for s in other_row if s["用途"] == other_use)
        assert other_now["子样状态"] == "待交接"
        assert other_now["交接回执号"] is None

        deferred = split_service.defer_subsample(
            c12_other["id"], reason="90mm 芯样无法同时满足两个 50mm 用途"
        )
        assert deferred["ok"] is True
        basis = deferred["entry"]["补采依据"]
        assert "90" in basis and "50" in basis and "40" in basis
        assert deferred["entry"]["待补采长度"] == 50
        assert deferred["entry"]["子样状态"] == STATE_DEFERRED

        # 先交接的用途仍可由实验室确认接收。
        received = split_service.confirm_receipt(c12_first["id"], received=50)
        assert received["ok"] is True
        assert received["entry"]["子样状态"] == STATE_RECEIVED

        overview = split_service.overview()
        c12 = next(r for r in overview["reconciliations"] if r["芯样编号"] == "C12")
        assert c12["已交接合计"] == 50          # 两项合计从未超过 90
        assert c12["已收长度"] == 50
        assert c12["待补采长度"] == 50           # 未做用途留下数量依据
        assert c12["剩余可交接"] == 40
        assert overview["totals"]["待补采长度"] == 50
        return c12, deferred["entry"]

    def test_c12_test_handover_first_then_retention_deferred(self, isolated_store):
        c12, deferred = self._drive_c12(USE_TEST)
        assert deferred["用途"] == USE_RETAIN
        assert c12["容量提示"] == "存在延后待补采用途"

    def test_c12_retention_handover_first_then_test_deferred(self, isolated_store):
        c12, deferred = self._drive_c12(USE_RETAIN)
        assert deferred["用途"] == USE_TEST
        # 两种顺序下硬不变量一致：交接合计 50 ≤ 90，延后依据 50。
        assert c12["已交接合计"] <= c12["实测长度"]

    def test_partial_strategy_commits_remaining_and_records_gap(self, isolated_store):
        result = submit_standard(c12_measured=90)
        c12_test = sub(result, "C12", USE_TEST)
        c12_retain = sub(result, "C12", USE_RETAIN)
        assert split_service.form_handover(c12_test["id"])["ok"] is True
        partial = split_service.form_handover(c12_retain["id"], strategy="partial")
        assert partial["ok"] is True
        row = partial["entry"]
        assert row["交接长度"] == 40          # 只占用剩余 40
        assert row["待补采长度"] == 10        # 距需求 50 的缺口作为补采依据
        overview = split_service.overview()
        c12 = next(r for r in overview["reconciliations"] if r["芯样编号"] == "C12")
        assert c12["已交接合计"] == 90        # 恰好不超过实测
        assert c12["剩余可交接"] == 0


class TestReconciliation:
    def test_received_length_and_variance_checked_separately(self, isolated_store):
        result = submit_standard()
        c11_test = sub(result, "C11", USE_TEST)
        split_service.form_handover(c11_test["id"], length=50)
        # 实验室实收 48mm：已收长度与待复核差额分别落账。
        confirmed = split_service.confirm_receipt(c11_test["id"], received=48, receiver="化验员小李")
        assert confirmed["ok"] is True
        row = confirmed["entry"]
        assert row["实收长度"] == 48
        assert row["已收长度"] == 48
        assert row["待复核差额"] == 2
        assert row["复核状态"] == "待复核"
        assert row["abnormal"] is True

        overview = split_service.overview()
        assert overview["totals"]["已收长度"] == 48
        assert overview["totals"]["待复核差额"] == 2
        c11 = next(r for r in overview["reconciliations"] if r["芯样编号"] == "C11")
        assert c11["已收长度"] == 48
        assert c11["待复核差额"] == 2

    def test_generic_material_action_confirms_subsample_with_receipt(self, isolated_store):
        result = submit_standard()
        c12_test = sub(result, "C12", USE_TEST)
        # 不经过分样专用接收接口，直接在材料取样清单上执行通用“取样确认”。
        entry, message = MaterialService().run_action(c12_test["id"], "取样确认")
        assert entry is not None
        assert "接收编号" in message
        assert entry["status"] == "已确认"
        assert entry["子样状态"] == STATE_RECEIVED
        assert entry["接收编号"].startswith("JS")

    def test_generic_material_action_aliases_for_handover_and_defer(self, isolated_store):
        result = submit_standard(c12_measured=90)
        c12_ly = sub(result, "C12", USE_RETAIN)
        c12_ky = sub(result, "C12", USE_TEST)
        # 通用动作别名也能形成交接回执（事务嵌套提交）。
        entry, message = MaterialService().run_action(c12_ly["id"], "形成交接回执")
        assert entry is not None and entry["子样状态"] == "已交接"
        assert entry["交接回执号"].startswith("HJ")
        # 第二笔 50 超容量：通用动作返回失败而不是写入超额交接。
        blocked_entry, blocked_msg = MaterialService().run_action(c12_ky["id"], "形成交接回执")
        assert blocked_entry is None and "超过实测长度" in blocked_msg
        # 延后别名登记待补采依据。
        deferred_entry, deferred_msg = MaterialService().run_action(c12_ky["id"], "延后登记补采")
        assert deferred_entry is not None
        assert deferred_entry["子样状态"] == STATE_DEFERRED
        assert deferred_entry["待补采长度"] == 50
        assert "待补采" in deferred_msg

    def test_business_validation_errors(self, isolated_store):
        assert split_service.submit_batch({"items": []})["ok"] is False
        bad_core = split_service.submit_batch({"items": [{"用途": USE_TEST, "需求长度": 50}]})
        assert bad_core["ok"] is False and "芯样编号" in bad_core["message"]
        bad_len = split_service.submit_batch({
            "items": [{"芯样编号": "C11", "用途": USE_TEST, "需求长度": 0}],
        })
        assert bad_len["ok"] is False
        missing = split_service.form_handover(99999)
        assert missing["ok"] is False
        # 已接收子样不能再延后。
        result = submit_standard()
        c11_test = sub(result, "C11", USE_TEST)
        split_service.confirm_receipt(c11_test["id"])
        assert split_service.defer_subsample(c11_test["id"])["ok"] is False
        # 更正不存在的芯样给出明确业务错误。
        assert split_service.correct_core_length("NOPE", 90)["ok"] is False


class TestHttpApi:
    def test_http_routes_full_scenario(self, isolated_store):
        pytest.importorskip("httpx")
        from fastapi.testclient import TestClient

        from app.main import app

        client = TestClient(app)
        health = client.get("/api/health").json()
        assert health["ok"] is True

        payload = {"批次号": "YB-HTTP-ACCEPT", "items": four_lines(100)}
        response = client.post("/api/core/split/submit", json=payload).json()
        assert response["ok"] is True and response["created"] == 4

        subs = client.get("/api/core/split/subsamples").json()["items"]
        c11ky = next(s for s in subs if s["上游芯样编号"] == "C11" and s["用途"] == USE_TEST)
        received = client.post(f"/api/core/split/subsamples/{c11ky['id']}/receive", json={}).json()
        assert received["ok"] is True and received["entry"]["接收编号"]

        duplicate = client.post("/api/core/split/submit", json=payload).json()
        assert duplicate["created"] == 0 and duplicate["kept"] == 4

        client.post("/api/core/measure", json={"芯样编号": "C12", "实测长度": 90})
        payload90 = {"批次号": "YB-HTTP-ACCEPT", "items": four_lines(90)}
        resubmit = client.post("/api/core/split/submit", json=payload90).json()
        assert resubmit["created"] == 0

        c12 = client.get("/api/core/split/subsamples?core=C12").json()["items"]
        ky = next(s for s in c12 if s["用途"] == USE_TEST)
        ly = next(s for s in c12 if s["用途"] == USE_RETAIN)
        assert client.post(f"/api/core/split/subsamples/{ky['id']}/handover", json={}).json()["ok"]
        blocked = client.post(f"/api/core/split/subsamples/{ly['id']}/handover", json={}).json()
        assert blocked["ok"] is False and blocked["details"]["code"] == "CAPACITY_EXCEEDED"
        deferred = client.post(f"/api/core/split/subsamples/{ly['id']}/defer", json={"原因": "不足"}).json()
        assert deferred["ok"] is True

        overview = client.get("/api/core/split/overview").json()
        assert overview["totals"]["待补采长度"] == 50
        material = client.get("/api/material?size=200").json()
        assert sum(1 for r in material["items"] if r.get("记录类别") == "芯样子样") == 4


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
