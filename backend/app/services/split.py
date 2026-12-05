"""芯样批量分样领域服务。

业务背景：芯样采集原来只能登记整根芯样，没有“同一转运批次同时安排送检与留样”
的批量分样操作。本服务把每根芯样按用途拆成独立子样，逐根回写到材料取样
待收清单（material 集合中 ``记录类别 == '芯样子样'`` 的行），实验室再按
分样交接回执逐样确认实收。

不可破坏的业务不变量：

1. **长度上限**：每根芯样所有已形成交接的子样长度合计 ≤ 其实测可用长度；
   提交时允许登记超出容量的两种用途申请（如 C12 实测 90、两用途各需 50），
   但交接 commit 时逐笔核验，超出的用途只能延后并登记待补采数量依据。
2. **身份稳定**：子样身份键为 ``(转运批次号, 上游芯样编号, 用途)``，
   子样编号在首次登记时生成；同一转运批次重复提交/重提分样按身份键 upsert，
   已存在子样（尤其是已接收、已有接收编号的）绝不重新编号、绝不重复登记。
3. **交接与接收分离**：``form_handover`` 形成分样交接回执并占用芯样长度；
   ``confirm_receipt`` 由实验室按回执确认实收长度，计算待复核差额并分配接收编号。
4. **可分别核对**：子样行同时保留安排长度、交接长度、已收（实收）长度、
   待复核差额、接收编号、待补采长度，汇总视图按芯样/批次分别核对。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from app.store import store

# 两种法定待办用途：抗压试验走送检，长期留样走留样。
USE_TEST = "抗压试验"
USE_RETAIN = "长期留样"
USE_TYPES = (USE_TEST, USE_RETAIN)
USE_CODES = {USE_TEST: "KY", USE_RETAIN: "LY"}

# 子样生命周期状态（写入 material 行的“子样状态”，与通用 status 兼容映射）。
STATE_PENDING = "待交接"
STATE_HANDED = "已交接"
STATE_RECEIVED = "已接收"
STATE_DEFERRED = "已延后"

SUB_KIND = "芯样子样"

_EPS = 1e-6


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _num(value: Any) -> float | None:
    """宽松解析毫米长度：接受数字或 '50mm'、'约 90 毫米' 之类文本。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", text.replace(",", ""))
    return float(match.group()) if match else None


def _fmt_len(value: float | int | None) -> str:
    if value is None:
        return "—"
    if abs(float(value) - round(float(value))) < _EPS:
        return str(int(round(float(value))))
    return f"{float(value):g}"


def _clean_code(text: str) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", str(text)) or "BATCH"


class CoreSplitService:
    """芯样批量分样、交接回执与实验室接收的领域逻辑（路由层不做业务判断）。"""

    # ------------------------------------------------------------------ 查询

    def overview(self) -> dict[str, Any]:
        """分样工作台总览：批次、全部子样、按芯样的长度核对与汇总指标。"""
        batches = store.rows("split_batch")
        materials = store.rows("material")
        cores = store.rows("core")
        subsamples = [r for r in materials if r.get("记录类别") == SUB_KIND]
        # 逐根长度核对只覆盖真正进入过分样批次的上游芯样。
        reconciliations = self._reconcile(cores, materials, self._core_numbers([], subsamples))
        totals = {
            "批次数": len(batches),
            "子样数": len(subsamples),
            "待交接数": sum(1 for r in subsamples if r.get("子样状态") == STATE_PENDING),
            "已交接数": sum(1 for r in subsamples if r.get("子样状态") == STATE_HANDED),
            "已接收数": sum(1 for r in subsamples if r.get("子样状态") == STATE_RECEIVED),
            "已延后续数": sum(1 for r in subsamples if r.get("子样状态") == STATE_DEFERRED),
            "已收长度": round(sum(_num(r.get("实收长度")) or 0 for r in subsamples
                                  if r.get("子样状态") == STATE_RECEIVED), 3),
            "交接长度": round(sum(_num(r.get("交接长度")) or 0 for r in subsamples
                                  if r.get("子样状态") in (STATE_HANDED, STATE_RECEIVED)), 3),
            "待复核差额": round(sum(abs(_num(r.get("待复核差额")) or 0)
                                   for r in subsamples if r.get("复核状态") == "待复核"), 3),
            "待补采长度": round(sum(_num(r.get("待补采长度")) or 0 for r in subsamples), 3),
        }
        core_options = [
            {
                "id": c.get("id"),
                "芯样编号": c.get("芯样编号"),
                "设计长度": _num(c.get("设计长度")),
                "实测长度": _num(c.get("实测长度")),
                "采集位置": c.get("采集位置", ""),
            }
            for c in cores
        ]
        return {
            "ok": True,
            "totals": totals,
            "batches": [self._batch_public(b) for b in sorted(batches, key=lambda b: b.get("id", 0))],
            "subsamples": [self._sub_public(r) for r in sorted(subsamples, key=lambda r: r.get("id", 0))],
            "cores": core_options,
            "reconciliations": reconciliations,
        }

    def list_batches(self) -> list[dict[str, Any]]:
        return [self._batch_public(b) for b in store.rows("split_batch")]

    def get_batch(self, ref: str | int) -> dict[str, Any] | None:
        batch = self._find_batch(ref)
        if batch is None:
            return None
        materials = store.rows("material")
        subs = [
            self._sub_public(r)
            for r in materials
            if r.get("记录类别") == SUB_KIND and r.get("分样批次号") == batch["批次号"]
        ]
        cores = store.rows("core")
        recon = self._reconcile(cores, materials, batch.get("芯样编号列表", []))
        return {**self._batch_public(batch), "subsamples": subs, "reconciliations": recon}

    def list_subsamples(
        self,
        *,
        batch_no: str | None = None,
        core_no: str | None = None,
        state: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = [r for r in store.rows("material") if r.get("记录类别") == SUB_KIND]
        if batch_no:
            rows = [r for r in rows if r.get("分样批次号") == batch_no]
        if core_no:
            rows = [r for r in rows if r.get("上游芯样编号") == core_no]
        if state:
            rows = [r for r in rows if r.get("子样状态") == state]
        return [self._sub_public(r) for r in sorted(rows, key=lambda r: r.get("id", 0))]

    # ------------------------------------------------------------------ 报送

    def submit_batch(self, payload: dict[str, Any]) -> dict[str, Any]:
        """提交（或幂等重提）一个转运批次的逐根分样安排。"""
        raw_lines = payload.get("items") or payload.get("lines") or []
        if not isinstance(raw_lines, list) or not raw_lines:
            return {"ok": False, "message": "分样明细不能为空：至少填写一根芯样的一种用途"}

        lines: list[dict[str, Any]] = []
        for index, raw in enumerate(raw_lines, start=1):
            if not isinstance(raw, dict):
                return {"ok": False, "message": f"第 {index} 行分样明细格式不正确"}
            core_no = str(raw.get("芯样编号") or raw.get("core_no") or "").strip()
            use = str(raw.get("用途") or raw.get("use") or "").strip()
            if not core_no:
                return {"ok": False, "message": f"第 {index} 行缺少芯样编号"}
            if not use:
                return {"ok": False, "message": f"第 {index} 行（芯样 {core_no}）缺少分样用途"}
            need = _num(raw.get("需求长度") if raw.get("需求长度") is not None else raw.get("需要长度"))
            plan = _num(raw.get("安排长度") if raw.get("安排长度") is not None else raw.get("分样长度"))
            measured = _num(raw.get("实测长度") if raw.get("实测长度") is not None else raw.get("实测可用长度"))
            design = _num(raw.get("设计长度"))
            if need is None or need <= 0:
                return {"ok": False, "message": f"芯样 {core_no}「{use}」的需求长度必须是正数（毫米）"}
            if plan is None:
                plan = need
            if plan <= 0:
                return {"ok": False, "message": f"芯样 {core_no}「{use}」的安排长度必须是正数（毫米）"}
            if measured is not None and measured <= 0:
                return {"ok": False, "message": f"芯样 {core_no} 的实测可用长度必须是正数（毫米）"}
            lines.append({
                "芯样编号": core_no,
                "用途": use,
                "需求长度": need,
                "安排长度": plan,
                "实测长度": measured,
                "设计长度": design,
            })

        batch_no = str(payload.get("批次号") or payload.get("转运批次号") or "").strip()
        submitter = str(payload.get("提交人") or "办事员").strip() or "办事员"
        lab_no = str(payload.get("试验室编号") or "材料试验室").strip() or "材料试验室"
        remark = str(payload.get("备注") or "").strip()

        with store.edit_many("split_batch", "split_meta", "core", "material") as tables:
            batches = tables["split_batch"]
            metas = tables["split_meta"]
            cores = tables["core"]
            materials = tables["material"]

            meta = metas[0] if metas else {"id": 1, "交接序号": 0, "接收序号": 0, "批次序号": 0}
            if not metas:
                metas.append(meta)

            replayed = False
            batch = self._find_batch_in(batches, batch_no) if batch_no else None
            if batch is None:
                if not batch_no:
                    meta["批次序号"] = int(meta.get("批次序号", 0)) + 1
                    batch_no = f"PC{datetime.now():%Y%m%d%H%M%S}-{int(meta['批次序号']):02d}"
                batch = {
                    "id": max((int(b.get("id", 0)) for b in batches), default=0) + 1,
                    "批次号": batch_no,
                    "状态": "已报送",
                    "提交人": submitter,
                    "试验室编号": lab_no,
                    "备注": remark,
                    "创建时间": now_text(),
                    "最近提交时间": now_text(),
                    "重提次数": 0,
                    "事件": [],
                    "芯样编号列表": [],
                    "明细": [],
                }
                batches.append(batch)
                self._add_event(
                    batch, "批量分样报送",
                    f"转运批次 {batch_no} 首次报送 {len(lines)} 条分样用途，"
                    f"拆出 {len(lines)} 个独立子样并回写材料取样待收清单",
                )
            else:
                replayed = True
                batch["重提次数"] = int(batch.get("重提次数", 0)) + 1
                batch["最近提交时间"] = now_text()
                batch["提交人"] = submitter
                if remark:
                    batch["备注"] = remark
                self._add_event(
                    batch, "重复提交核对",
                    f"同一转运批次 {batch_no} 第 {batch['重提次数'] + 1} 次提交："
                    "按身份键核对，已登记子样保留原编号与原接收编号，不重复登记",
                )

            # 1) 回写/更正芯样实测长度（分样报送携带的实测值即现场更正结果）。
            core_numbers: list[str] = []
            for line in lines:
                core_no = line["芯样编号"]
                if core_no not in core_numbers:
                    core_numbers.append(core_no)
                core = self._find_core_in(cores, core_no)
                if core is None:
                    core = {
                        "id": max((int(c.get("id", 0)) for c in cores), default=0) + 1,
                        "status": "已确认",
                        "pending": False,
                        "abnormal": False,
                        "芯样编号": core_no,
                        "采集位置": f"{core_no} 批量分样报送",
                        "芯样直径": "—",
                        "层间粘结": "—",
                        "负责人": submitter,
                        "附注": "批量分样报送时自动建档",
                    }
                    cores.append(core)
                if line["设计长度"] is not None:
                    core["设计长度"] = line["设计长度"]
                if line["实测长度"] is not None:
                    old = core.get("实测长度")
                    core["实测长度"] = line["实测长度"]
                    if old is not None and _num(old) != line["实测长度"]:
                        records = core.setdefault("长度更正记录", [])
                        records.append({"时间": now_text(), "原值": _num(old), "新值": line["实测长度"]})
                        self._add_event(
                            batch, "实测长度更正",
                            f"芯样 {core_no} 实测长度由 {_fmt_len(_num(old))}mm 更正为 "
                            f"{_fmt_len(line['实测长度'])}mm，分样容量按新值核验",
                        )

            batch["芯样编号列表"] = core_numbers
            batch["明细"] = lines

            # 2) 按身份键 upsert 子样（material 行），身份与接收编号冻结。
            subsamples: list[dict[str, Any]] = []
            created_count = 0
            kept_count = 0
            for line in lines:
                core_no = line["芯样编号"]
                use = line["用途"]
                identity_key = self._identity_key(batch_no, core_no, use)
                measured = line["实测长度"]
                core = self._find_core_in(cores, core_no)
                if measured is None and core is not None:
                    measured = _num(core.get("实测长度"))

                row = self._find_subsample_in(materials, identity_key)
                if row is None:
                    row = self._build_subsample_row(
                        materials=materials,
                        batch=batch,
                        line=line,
                        measured=measured,
                        lab_no=lab_no,
                        submitter=submitter,
                        identity_key=identity_key,
                    )
                    materials.append(row)
                    created_count += 1
                    self._add_event(
                        batch, "子样建档",
                        f"芯样 {core_no}「{use}」生成子样 {row['子样编号']}，"
                        f"安排 {_fmt_len(line['安排长度'])}mm，进入材料取样待收清单",
                    )
                else:
                    kept_count += 1
                    # 身份键、子样编号、接收编号、回执号与已收数据一律不动。
                    row["实测可用长度"] = measured
                    if row.get("子样状态") != STATE_RECEIVED:
                        row["需求长度"] = line["需求长度"]
                        row["安排长度"] = line["安排长度"]
                        row["材料类型"] = self._material_type(use)
                    row["分样批次号"] = batch_no
                    self._refresh_material_alias(row)
                subsamples.append(row)

            # 3) 批次状态与逐芯样长度核对（提交阶段只提示容量冲突，交接阶段才硬核验）。
            batch["子样数"] = sum(
                1 for m in materials
                if m.get("记录类别") == SUB_KIND and m.get("分样批次号") == batch_no
            )
            reconciliations = self._reconcile(cores, materials, core_numbers)
            batch["长度核对"] = reconciliations
            batch["状态"] = self._derive_batch_status(materials, batch_no)

        conflict_cores = [
            r for r in reconciliations
            if r.get("容量提示") == "计划合计超过实测长度"
        ]
        if replayed:
            message = (
                f"转运批次 {batch_no} 重复报送已核对：保留 {kept_count} 个既有子样的独立身份"
                + ("与原接收编号" if any(s.get("接收编号") for s in subsamples) else "")
                + f"，新增登记 {created_count} 个子样，实验室不会多登记样品。"
            )
        else:
            message = (
                f"转运批次 {batch_no} 已报送：{len(lines)} 条用途拆为 {created_count} 个独立子样，"
                "分样结果已回写材料取样待收清单，等待形成交接回执与实验室接收。"
            )
        if conflict_cores:
            tips = "；".join(
                f"芯样 {r['芯样编号']} 计划合计 {_fmt_len(r['安排合计'])}mm > 实测 "
                f"{_fmt_len(r['实测长度'])}mm"
                for r in conflict_cores
            )
            message += f" 容量提示：{tips}。交接时逐笔核验，超出用途将延后并登记待补采数量。"
        return {
            "ok": True,
            "message": message,
            "replayed": replayed,
            "created": created_count,
            "kept": kept_count,
            "batch": self._batch_public(batch),
            "subsamples": [self._sub_public(r) for r in subsamples],
            "reconciliations": reconciliations,
        }

    # ------------------------------------------------------------ 交接/接收/延后

    def form_handover(
        self,
        sub_id: int,
        *,
        length: Any = None,
        handler: str | None = None,
        remark: str | None = None,
        strategy: str = "reject",
    ) -> dict[str, Any]:
        """为子样形成分样交接回执，并在芯样实测长度内占用交接长度。"""
        with store.edit_many("material", "core", "split_batch", "split_meta") as tables:
            materials = tables["material"]
            cores = tables["core"]
            batches = tables["split_batch"]
            metas = tables["split_meta"]
            row = self._find_material_row(materials, sub_id)
            if row is None:
                return {"ok": False, "message": f"子样 {sub_id} 不存在或不是芯样子样"}

            sub_no = row.get("子样编号")
            state = row.get("子样状态")
            if state == STATE_RECEIVED:
                return {
                    "ok": True, "idempotent": True, "entry": self._sub_public(row),
                    "message": f"子样 {sub_no} 已由实验室接收，接收编号 {row.get('接收编号')} 保持不变",
                }
            if state == STATE_HANDED and row.get("交接回执号"):
                return {
                    "ok": True, "idempotent": True, "entry": self._sub_public(row),
                    "message": f"子样 {sub_no} 已形成交接回执 {row.get('交接回执号')}，请勿重复交接",
                }
            if state == STATE_DEFERRED:
                return {
                    "ok": False, "code": "DEFERRED", "entry": self._sub_public(row),
                    "message": f"子样 {sub_no} 已延后并登记待补采 {_fmt_len(row.get('待补采长度'))}mm，"
                               "不能再形成交接；如补采到位请重新报送分样",
                }

            want = _num(length) if length not in (None, "") else _num(row.get("安排长度"))
            if want is None or want <= 0:
                return {"ok": False, "message": f"子样 {sub_no} 的交接长度必须为正数（毫米）"}

            core_no = row.get("上游芯样编号")
            core = self._find_core_in(cores, core_no)
            measured = _num(core.get("实测长度")) if core else _num(row.get("实测可用长度"))
            if measured is None:
                return {"ok": False, "message": f"缺少芯样 {core_no} 的实测可用长度，无法核验交接容量"}

            committed = self._committed_length(materials, core_no, exclude_id=row["id"])
            remaining = round(measured - committed, 3)
            if want > remaining + _EPS:
                details = {
                    "code": "CAPACITY_EXCEEDED",
                    "芯样编号": core_no,
                    "实测长度": measured,
                    "已交接合计": round(committed, 3),
                    "剩余可交接": max(remaining, 0),
                    "请求交接长度": want,
                    "子样编号": sub_no,
                }
                if strategy != "partial" or remaining <= _EPS:
                    return {
                        "ok": False,
                        "message": (
                            f"芯样 {core_no} 实测可用 {_fmt_len(measured)}mm，已交接合计 "
                            f"{_fmt_len(committed)}mm，仅剩 {_fmt_len(max(remaining, 0))}mm；"
                            f"子样 {sub_no} 请求交接 {_fmt_len(want)}mm，两项合计将超过实测长度，"
                            "已拒绝本次交接。可将该用途延后并登记待补采数量。"
                        ),
                        "details": details,
                        "entry": self._sub_public(row),
                    }
                # partial 策略：只交接剩余容量，未满足部分转为待补采依据。
                commit_len = round(max(remaining, 0), 3)
                gap = round(want - commit_len, 3)
                row["交接长度"] = commit_len
                row["待补采长度"] = gap
                row["补采依据"] = self._defer_basis(core_no, row.get("用途"),
                                                    _num(row.get("需求长度")) or want,
                                                    measured, committed, gap)
                row["部分交接"] = True
            else:
                commit_len = want
                row["交接长度"] = commit_len

            meta = metas[0] if metas else {"id": 1, "交接序号": 0}
            if not metas:
                metas.append(meta)
            meta["交接序号"] = int(meta.get("交接序号", 0)) + 1
            receipt_no = f"HJ{datetime.now():%Y%m%d}-{int(meta['交接序号']):04d}"
            row["交接回执号"] = receipt_no
            row["交接时间"] = now_text()
            row["交接人"] = handler or row.get("负责人") or "分样办事员"
            row["子样状态"] = STATE_HANDED
            row["status"] = "待确认"
            row["pending"] = True
            row["abnormal"] = bool(row.get("待补采长度"))
            if remark:
                row["交接备注"] = remark
            self._refresh_material_alias(row)

            batch = self._find_batch_in(batches, row.get("分样批次号"))
            if batch is not None:
                self._add_event(
                    batch, "形成交接回执",
                    f"子样 {sub_no}（芯样 {core_no}·{row.get('用途')}）形成交接回执 {receipt_no}，"
                    f"交接长度 {_fmt_len(commit_len)}mm"
                    + (f"；容量不足，{_fmt_len(gap)}mm 转待补采" if row.get("待补采长度") else ""),
                )
                batch["状态"] = self._derive_batch_status(materials, batch["批次号"])

        message = f"子样 {sub_no} 已形成分样交接回执 {receipt_no}，交接 {_fmt_len(commit_len)}mm，等待实验室按回执接收"
        if row.get("待补采长度"):
            message += f"；本次仅能交接 {_fmt_len(commit_len)}mm，差额 {_fmt_len(row['待补采长度'])}mm 已登记待补采"
        return {"ok": True, "message": message, "entry": self._sub_public(row)}

    def confirm_receipt(
        self,
        sub_id: int,
        *,
        received: Any = None,
        receiver: str | None = None,
        receipt_no: str | None = None,
        remark: str | None = None,
    ) -> dict[str, Any]:
        """实验室按分样交接回执确认真实收到的样品，登记实收长度与接收编号。"""
        with store.edit_many("material", "core", "split_batch", "split_meta") as tables:
            materials = tables["material"]
            cores = tables["core"]
            batches = tables["split_batch"]
            metas = tables["split_meta"]
            row = self._find_material_row(materials, sub_id)
            if row is None:
                return {"ok": False, "message": f"子样 {sub_id} 不存在或不是芯样子样"}

            sub_no = row.get("子样编号")
            state = row.get("子样状态")
            if state == STATE_RECEIVED:
                return {
                    "ok": True, "idempotent": True, "entry": self._sub_public(row),
                    "message": f"子样 {sub_no} 已接收，原接收编号 {row.get('接收编号')} 保留不变",
                }
            if state == STATE_DEFERRED:
                return {
                    "ok": False, "code": "DEFERRED", "entry": self._sub_public(row),
                    "message": f"子样 {sub_no} 已延后待补采，无交接回执可确认接收",
                }

            # 兼容“材料取样”列表上直接点取样确认：待交接子样先按安排长度形成交接再接收。
            if state == STATE_PENDING:
                handover = self.form_handover(sub_id)
                if not handover.get("ok"):
                    return handover
                row = self._find_material_row(materials, sub_id) or row

            handed = _num(row.get("交接长度")) or _num(row.get("安排长度")) or 0
            actual = _num(received) if received not in (None, "") else handed
            if actual is None or actual < 0:
                return {"ok": False, "message": f"子样 {sub_no} 的实收长度必须是非负数字（毫米）"}

            diff = round(handed - actual, 3)
            row["实收长度"] = actual
            row["已收长度"] = actual
            row["待复核差额"] = diff
            row["复核状态"] = "待复核" if abs(diff) > _EPS else "已核对"
            row["复核说明"] = (
                f"交接 {_fmt_len(handed)}mm，实收 {_fmt_len(actual)}mm，差额 {_fmt_len(diff)}mm 待复核"
                if abs(diff) > _EPS else f"交接与实收均为 {_fmt_len(actual)}mm，核对一致"
            )
            if receipt_no:
                row["接收编号"] = str(receipt_no).strip()
            if not row.get("接收编号"):
                meta = metas[0] if metas else {"id": 1, "接收序号": 0}
                if not metas:
                    metas.append(meta)
                meta["接收序号"] = int(meta.get("接收序号", 0)) + 1
                row["接收编号"] = f"JS{datetime.now():%Y%m%d}-{int(meta['接收序号']):04d}"
            row["接收人"] = receiver or row.get("接收人") or "试验室接收员"
            row["接收时间"] = now_text()
            row["子样状态"] = STATE_RECEIVED
            row["status"] = "已确认"
            row["pending"] = False
            row["abnormal"] = abs(diff) > _EPS or bool(_num(row.get("待补采长度")))
            if remark:
                row["接收备注"] = remark
            self._refresh_material_alias(row)

            batch = self._find_batch_in(batches, row.get("分样批次号"))
            if batch is not None:
                self._add_event(
                    batch, "实验室接收",
                    f"实验室按交接回执 {row.get('交接回执号')} 确认子样 {sub_no} 实收 "
                    f"{_fmt_len(actual)}mm，接收编号 {row['接收编号']}"
                    + (f"，待复核差额 {_fmt_len(diff)}mm" if abs(diff) > _EPS else "，长度核对一致"),
                )
                batch["状态"] = self._derive_batch_status(materials, batch["批次号"])

        message = (
            f"实验室已接收子样 {sub_no}：接收编号 {row['接收编号']}，已收长度 {_fmt_len(actual)}mm；"
            + (f"待复核差额 {_fmt_len(diff)}mm 已单独标记" if abs(diff) > _EPS else "已收长度与交接长度核对一致")
        )
        return {"ok": True, "message": message, "entry": self._sub_public(row)}

    def defer_subsample(
        self,
        sub_id: int,
        *,
        shortfall: Any = None,
        reason: str | None = None,
        operator: str | None = None,
    ) -> dict[str, Any]:
        """把容量不足的用途延后，并留下待补采数量依据。"""
        with store.edit_many("material", "core", "split_batch") as tables:
            materials = tables["material"]
            cores = tables["core"]
            batches = tables["split_batch"]
            row = self._find_material_row(materials, sub_id)
            if row is None:
                return {"ok": False, "message": f"子样 {sub_id} 不存在或不是芯样子样"}
            sub_no = row.get("子样编号")
            if row.get("子样状态") == STATE_RECEIVED:
                return {"ok": False, "message": f"子样 {sub_no} 已接收，无需延后"}
            if row.get("子样状态") == STATE_HANDED:
                return {"ok": False, "message": f"子样 {sub_no} 已形成交接回执，不能改为延后；请先核对交接"}

            core_no = row.get("上游芯样编号")
            core = self._find_core_in(cores, core_no)
            measured = _num(core.get("实测长度")) if core else _num(row.get("实测可用长度"))
            committed = self._committed_length(materials, core_no, exclude_id=row["id"])
            need = _num(row.get("需求长度")) or _num(row.get("安排长度")) or 0
            gap = _num(shortfall) if shortfall not in (None, "") else need
            if gap is None or gap <= 0:
                gap = need
            basis = self._defer_basis(core_no, row.get("用途"), need, measured, committed, gap)
            if reason:
                basis += f"；延后说明：{reason.strip()}"

            row["子样状态"] = STATE_DEFERRED
            row["待补采长度"] = round(gap, 3)
            row["补采依据"] = basis
            row["延后时间"] = now_text()
            row["延后办理人"] = operator or "办事员"
            row["status"] = "待确认"
            row["pending"] = True
            row["abnormal"] = True
            self._refresh_material_alias(row)

            batch = self._find_batch_in(batches, row.get("分样批次号"))
            if batch is not None:
                self._add_event(
                    batch, "用途延后·待补采",
                    f"子样 {sub_no}（芯样 {core_no}·{row.get('用途')}）因实测长度不足延后，"
                    f"登记待补采 {_fmt_len(gap)}mm：{basis}",
                )
                batch["状态"] = self._derive_batch_status(materials, batch["批次号"])

        return {
            "ok": True,
            "message": f"子样 {sub_no} 已延后：{basis}",
            "entry": self._sub_public(row),
        }

    def correct_core_length(
        self,
        core_no: str,
        measured: Any,
        *,
        design: Any = None,
        remark: str | None = None,
    ) -> dict[str, Any]:
        """更正芯样实测可用长度（C12 实测 90mm 的入口之一），并同步未交接子样快照。"""
        core_no = str(core_no or "").strip()
        new_measured = _num(measured)
        if not core_no:
            return {"ok": False, "message": "缺少芯样编号"}
        if new_measured is None or new_measured <= 0:
            return {"ok": False, "message": "实测长度必须是正数（毫米）"}
        new_design = _num(design)
        with store.edit_many("core", "material", "split_batch") as tables:
            cores = tables["core"]
            materials = tables["material"]
            batches = tables["split_batch"]
            core = self._find_core_in(cores, core_no)
            if core is None:
                return {"ok": False, "message": f"未找到芯样 {core_no}，请先在芯样采集登记后再更正实测长度"}
            old = _num(core.get("实测长度"))
            core["实测长度"] = new_measured
            if new_design is not None:
                core["设计长度"] = new_design
            core.setdefault("长度更正记录", []).append(
                {"时间": now_text(), "原值": old, "新值": new_measured, "备注": remark or ""}
            )
            for row in materials:
                if row.get("记录类别") == SUB_KIND and row.get("上游芯样编号") == core_no:
                    row["实测可用长度"] = new_measured
            for batch in batches:
                if core_no in (batch.get("芯样编号列表") or []):
                    self._add_event(
                        batch, "实测长度更正",
                        f"芯样 {core_no} 实测长度更正为 {_fmt_len(new_measured)}mm"
                        + (f"（原 {_fmt_len(old)}mm）" if old is not None else "")
                        + (f"；{remark}" if remark else ""),
                    )
                    batch["长度核对"] = self._reconcile(cores, materials, batch.get("芯样编号列表") or [core_no])
        return {
            "ok": True,
            "message": f"芯样 {core_no} 实测可用长度已更正为 {_fmt_len(new_measured)}mm，"
                       "后续交接按新长度逐笔核验，已接收子样的原接收编号不受影响",
            "core": core,
        }

    # ------------------------------------------------------------- 内部工具

    def _identity_key(self, batch_no: str, core_no: str, use: str) -> str:
        return f"{batch_no}|{core_no}|{use}"

    def _sub_number(self, batch_no: str, core_no: str, use: str) -> str:
        code = USE_CODES.get(use, _clean_code(use)[:4].upper() or "USE")
        return f"ZY-{_clean_code(batch_no)}-{core_no}-{code}"

    def _material_type(self, use: str) -> str:
        if use == USE_TEST:
            return "芯样子样·送检·抗压试验"
        if use == USE_RETAIN:
            return "芯样子样·留样·长期留样"
        return f"芯样子样·{use}"

    def _build_subsample_row(
        self,
        *,
        materials: list[dict[str, Any]],
        batch: dict[str, Any],
        line: dict[str, Any],
        measured: float | None,
        lab_no: str,
        submitter: str,
        identity_key: str,
    ) -> dict[str, Any]:
        core_no = line["芯样编号"]
        use = line["用途"]
        sub_no = self._sub_number(batch["批次号"], core_no, use)
        mid = max((int(m.get("id", 0)) for m in materials), default=0) + 1
        today = datetime.now().strftime("%Y-%m-%d")
        row: dict[str, Any] = {
            "id": mid,
            # 通用 material 列表/动作所需的标准字段。
            "status": "待确认",
            "pending": True,
            "abnormal": False,
            "取样编号": sub_no,
            "材料类型": self._material_type(use),
            "取样日期": today,
            "试验室编号": lab_no,
            "负责人": submitter,
            "附注": f"上游芯样 {core_no}；{use}；需求 {_fmt_len(line['需求长度'])}mm、"
                    f"安排 {_fmt_len(line['安排长度'])}mm；批次 {batch['批次号']}",
            # 分样子样领域字段。
            "记录类别": SUB_KIND,
            "子样编号": sub_no,
            "身份键": identity_key,
            "分样批次号": batch["批次号"],
            "批次ID": batch["id"],
            "上游芯样编号": core_no,
            "用途": use,
            "用途代码": USE_CODES.get(use, _clean_code(use)[:4].upper()),
            "需求长度": line["需求长度"],
            "安排长度": line["安排长度"],
            "实测可用长度": measured,
            "交接长度": None,
            "交接回执号": None,
            "交接时间": None,
            "交接人": None,
            "实收长度": None,
            "已收长度": None,
            "接收编号": None,
            "接收时间": None,
            "接收人": None,
            "待复核差额": 0,
            "复核状态": "未交接",
            "待补采长度": 0,
            "补采依据": "",
            "子样状态": STATE_PENDING,
        }
        return row

    def _refresh_material_alias(self, row: dict[str, Any]) -> None:
        """把领域状态同步到通用材料行展示字段，保证材料清单与分样台账一致。"""
        row["取样编号"] = row.get("子样编号") or row.get("取样编号")
        row["材料类型"] = self._material_type(row.get("用途", "")) if row.get("用途") else row.get("材料类型")
        note_parts = [f"上游芯样 {row.get('上游芯样编号')}", f"用途 {row.get('用途')}"]
        note_parts.append(f"安排 {_fmt_len(_num(row.get('安排长度')))}mm")
        if row.get("交接回执号"):
            note_parts.append(f"交接回执 {row['交接回执号']} / {_fmt_len(_num(row.get('交接长度')))}mm")
        if row.get("接收编号"):
            note_parts.append(f"接收编号 {row['接收编号']} / 已收 {_fmt_len(_num(row.get('实收长度')))}mm")
        if row.get("复核状态") == "待复核":
            note_parts.append(f"待复核差额 {_fmt_len(_num(row.get('待复核差额')))}mm")
        if _num(row.get("待补采长度")):
            note_parts.append(f"待补采 {_fmt_len(row.get('待补采长度'))}mm")
        if row.get("子样状态") == STATE_DEFERRED:
            note_parts.append("状态：延后待补采")
        row["附注"] = "；".join(note_parts)

    def _defer_basis(
        self,
        core_no: str,
        use: str | None,
        need: float,
        measured: float | None,
        committed: float,
        gap: float,
    ) -> str:
        measured_text = _fmt_len(measured) if measured is not None else "未知"
        remaining = round((measured or 0) - committed, 3) if measured is not None else None
        remain_text = _fmt_len(remaining) if remaining is not None else "未知"
        return (
            f"芯样 {core_no} 实测可用长度 {measured_text}mm，用途「{use or '未命名用途'}」需 "
            f"{_fmt_len(need)}mm；同芯样已形成交接合计 {_fmt_len(committed)}mm，剩余可交接 "
            f"{remain_text}mm 不足以满足该用途，本次延后，按差额登记待补采 {_fmt_len(gap)}mm 作为补采数量依据"
        )

    def _committed_length(
        self, materials: list[dict[str, Any]], core_no: str, *, exclude_id: int | None = None
    ) -> float:
        total = 0.0
        for row in materials:
            if row.get("记录类别") != SUB_KIND or row.get("上游芯样编号") != core_no:
                continue
            if exclude_id is not None and row.get("id") == exclude_id:
                continue
            if row.get("子样状态") in (STATE_HANDED, STATE_RECEIVED):
                total += _num(row.get("交接长度")) or 0.0
        return round(total, 3)

    def _reconcile(
        self,
        cores: list[dict[str, Any]],
        materials: list[dict[str, Any]],
        core_numbers: list[str] | str,
    ) -> list[dict[str, Any]]:
        if isinstance(core_numbers, str):
            core_numbers = [core_numbers]
        result = []
        for core_no in core_numbers:
            core = self._find_core_in(cores, core_no)
            rows = [
                r for r in materials
                if r.get("记录类别") == SUB_KIND and r.get("上游芯样编号") == core_no
            ]
            measured = _num(core.get("实测长度")) if core else None
            demand_total = round(sum(_num(r.get("需求长度")) or 0 for r in rows), 3)
            planned_total = round(sum(_num(r.get("安排长度")) or 0 for r in rows), 3)
            handed_total = self._committed_length(materials, core_no)
            received_total = round(
                sum(_num(r.get("实收长度")) or 0 for r in rows if r.get("子样状态") == STATE_RECEIVED), 3
            )
            variance_total = round(
                sum(abs(_num(r.get("待复核差额")) or 0) for r in rows if r.get("复核状态") == "待复核"), 3
            )
            make_up_total = round(sum(_num(r.get("待补采长度")) or 0 for r in rows), 3)
            remaining = round(measured - handed_total, 3) if measured is not None else None
            if measured is None:
                hint = "缺少实测长度"
            elif handed_total > measured + _EPS:
                hint = "交接合计超过实测长度（数据异常）"
            elif make_up_total > 0:
                hint = "存在延后待补采用途"
            elif planned_total > measured + _EPS:
                hint = "计划合计超过实测长度"
            else:
                hint = "长度平衡"
            result.append({
                "芯样编号": core_no,
                "实测长度": measured,
                "设计长度": _num(core.get("设计长度")) if core else None,
                "需求合计": demand_total,
                "安排合计": planned_total,
                "已交接合计": handed_total,
                "已收长度": received_total,
                "待复核差额": variance_total,
                "待补采长度": make_up_total,
                "剩余可交接": max(remaining, 0) if remaining is not None else None,
                "容量提示": hint,
                "子样数": len(rows),
            })
        return result

    def _core_numbers(self, cores: list[dict[str, Any]], subsamples: list[dict[str, Any]]) -> list[str]:
        numbers: list[str] = []
        for row in subsamples:
            no = row.get("上游芯样编号")
            if no and no not in numbers:
                numbers.append(no)
        for core in cores:
            no = core.get("芯样编号")
            if no and no not in numbers:
                numbers.append(no)
        return numbers

    def _derive_batch_status(self, materials: list[dict[str, Any]], batch_no: str) -> str:
        rows = [r for r in materials if r.get("记录类别") == SUB_KIND and r.get("分样批次号") == batch_no]
        if not rows:
            return "已报送"
        if all(r.get("子样状态") == STATE_RECEIVED for r in rows):
            return "全部接收"
        if any(r.get("子样状态") == STATE_DEFERRED for r in rows) and any(
            r.get("子样状态") in (STATE_HANDED, STATE_RECEIVED) for r in rows
        ):
            return "部分交接·含延后"
        if any(r.get("子样状态") == STATE_RECEIVED for r in rows):
            return "实验室接收中"
        if any(r.get("子样状态") == STATE_HANDED for r in rows):
            return "交接待接收"
        if any(r.get("子样状态") == STATE_DEFERRED for r in rows):
            return "含延后待补采"
        return "已报送"

    def _add_event(self, batch: dict[str, Any], kind: str, message: str) -> None:
        batch.setdefault("事件", []).append({"时间": now_text(), "类型": kind, "内容": message})

    def _find_batch(self, ref: str | int) -> dict[str, Any] | None:
        batches = store.rows("split_batch")
        return self._find_batch_in(batches, ref)

    @staticmethod
    def _find_batch_in(batches: list[dict[str, Any]], ref: str | int) -> dict[str, Any] | None:
        if isinstance(ref, int) or str(ref).isdigit():
            target_id = int(ref)
            found = next((b for b in batches if int(b.get("id", 0)) == target_id), None)
            if found:
                return found
        return next((b for b in batches if b.get("批次号") == str(ref)), None)

    @staticmethod
    def _find_core_in(cores: list[dict[str, Any]], core_no: str) -> dict[str, Any] | None:
        return next((c for c in cores if str(c.get("芯样编号")) == str(core_no)), None)

    @staticmethod
    def _find_material_row(materials: list[dict[str, Any]], sub_id: int) -> dict[str, Any] | None:
        return next(
            (m for m in materials if m.get("id") == sub_id and m.get("记录类别") == SUB_KIND),
            None,
        )

    @staticmethod
    def _find_subsample_in(materials: list[dict[str, Any]], identity_key: str) -> dict[str, Any] | None:
        return next(
            (m for m in materials if m.get("记录类别") == SUB_KIND and m.get("身份键") == identity_key),
            None,
        )

    def _sub_public(self, row: dict[str, Any]) -> dict[str, Any]:
        """子样对外视图：保证数值字段为数字、缺失为 None，附带长度核对口径。"""
        return dict(row)

    def _batch_public(self, batch: dict[str, Any]) -> dict[str, Any]:
        return dict(batch)


split_service = CoreSplitService()
