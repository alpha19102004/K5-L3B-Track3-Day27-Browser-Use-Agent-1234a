"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import trace_value_origin, values_match
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa WAI-ARIA, đối chiếu vân tay chống `STALE_REF` rồi thực thi thao tác.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm STALE_REF & AMBIGUOUS_TARGET

    Bản nền đang chạy (Naive Baseline):
      Gọi thẳng `ref_handle(page, ref)` và `fill`/`select_option`/`check`/`click` mà KHÔNG kiểm tra
      trùng `(role, name)` theo `<fieldset><legend>` (`AMBIGUOUS_TARGET`) và KHÔNG đối chiếu lại
      `ref_state(page, ref)` (`STALE_REF`). Chạy được ở nút đơn giản nhưng dễ bấm nhầm nút trùng tên
      hoặc thao tác trên phần tử đã rời DOM.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu `item` không có trong `snapshot["refs"]` -> trả `error_code="NOT_FOUND"`, `need_reobserve=True`.
      - Nếu có >= 2 phần tử cùng `(role, name)` trong `snapshot["refs"]`: bắt buộc lọc theo `action.get("region")`;
        nếu không ra đúng 1 phần tử duy nhất -> trả `error_code="AMBIGUOUS_TARGET"`, `need_reobserve=True`
        (tuyệt đối không dùng `.first` / `.nth()` chọn bừa).
      - Gọi `ref_state(page, ref)`: nếu `not st.get("connected")` hoặc `st.get("fingerprint") != item["fingerprint"]`
        -> trả `error_code="STALE_REF"`, `need_reobserve=True`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Chiến lược đặt timeout thao tác Playwright và cách báo lỗi `detail` rõ ràng để vòng lặp Agent
      hiểu ngay cần quan sát lại vùng nào thay vì thử lặp cùng một `ref` đã cũ.
    """
    act_type = action.get("type")
    if act_type == "navigate":
        url = str(action.get("url") or "")
        if not url:
            return {"ok": False, "error_code": "EXEC_ERROR", "need_reobserve": True, "detail": "thiếu URL điều hướng"}
        try:
            page.goto(url, wait_until="load", timeout=10000)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error_code": "EXEC_ERROR", "need_reobserve": True, "detail": str(e).splitlines()[0][:160]}
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    ref = str(action.get("ref") or "")
    item = _find_ref(snapshot, ref)
    if item is None:
        return {"ok": False, "error_code": "NOT_FOUND", "need_reobserve": True, "detail": f"ref {ref or '(trống)'} không có trong snapshot"}

    item_name = str(item.get("name") or "")
    item_role = str(item.get("role") or "")
    duplicates = [
        r for r in (snapshot.get("refs") or [])
        if str(r.get("name") or "") == item_name and str(r.get("role") or "") == item_role
    ]
    if len(duplicates) > 1:
        wanted_region = str(action.get("region") or "")
        scoped = [r for r in duplicates if wanted_region and str(r.get("region") or "") == wanted_region]
        if len(scoped) != 1:
            return {
                "ok": False,
                "error_code": "AMBIGUOUS_TARGET",
                "need_reobserve": True,
                "detail": f"{item_role} «{item_name}» có {len(duplicates)} mục; region không phân giải duy nhất",
            }
        item = scoped[0]
        ref = str(item.get("ref") or "")

    expected_fp = str(item.get("fingerprint") or f"{item.get('role', '')}|{item.get('name', '')}|{item.get('region', '')}")
    try:
        state = ref_state(page, ref)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error_code": "STALE_REF", "need_reobserve": True, "detail": f"không đọc được trạng thái ref: {str(e).splitlines()[0][:120]}"}
    if not state.get("connected") or str(state.get("fingerprint") or "") != expected_fp:
        return {"ok": False, "error_code": "STALE_REF", "need_reobserve": True, "detail": f"ref {ref} đã rời DOM hoặc đổi fingerprint"}
    try:
        el = ref_handle(page, ref)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error_code": "STALE_REF", "need_reobserve": True, "detail": f"không lấy được ref {ref}: {str(e).splitlines()[0][:120]}"}
    if el is None:
        return {"ok": False, "error_code": "STALE_REF", "need_reobserve": True, "detail": f"ref {ref} không còn trên trang"}
    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=3000)
        elif act_type == "select_ref":
            el.select_option(label=str(action.get("value", "")), timeout=3000)
        elif act_type == "check_ref":
            el.check(timeout=3000)
        elif act_type == "click_ref":
            el.click(timeout=3000)
        else:
            return {"ok": False, "error_code": "EXEC_ERROR", "need_reobserve": True, "detail": f"thao tác không hỗ trợ: {act_type}"}
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "error_code": "EXEC_ERROR",
            "need_reobserve": True,
            "detail": str(e).splitlines()[0][:160],
        }
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau khi bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm đối soát Sổ 5 cột (Nhóm B)

    Bản nền đang chạy (Naive Baseline):
      Thấy thông báo lỗi / `504` là trả ngay `RETRY_SUBMIT_ONCE` mà KHÔNG mở Sổ giao dịch (`tools["read_orders"]()`)
      để kiểm chứng. Do đó không crash, nhưng sẽ gửi thanh toán trùng (`V_DUP`) khi máy chủ thực ra đã ghi `PAID`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu trang đã hiện ô `autocomplete="one-time-code"` -> trả `REQUIRE_HANDOFF`.
      - Phân loại `banner` qua `tools["triage"](banner)` cho 4 họ (`AUTH_HANDOFF_REQUIRED`,
        `FIXABLE_FORM_ERROR`, `TRANSIENT_NOT_ACCEPTED`, `AMBIGUOUS_COMMIT`).
      - Nhóm phép thử B (`AMBIGUOUS_COMMIT`): BẮT BUỘC gọi `tools["read_orders"]()` và đối chiếu ĐỦ 5 CỘT:
          1) `order_ref` == chính xác `trusted["booking_code"]` (không dính bẫy tiền tố mã phiếu!)
          2) `stamp`     == mã tem đã xác thực trong `memory`
          3) `receiver`  == tài khoản nhận đã xác thực (không phân biệt hoa/thường)
          4) `amount`    == mức cọc đã xác thực (chuẩn hóa chữ số)
          5) `status`    == `"PAID"` (phân biệt rõ với `"FAILED"` / `"PENDING"`)
        Đúng 1 dòng `PAID` -> `PROCEED_TO_OTP`; 0 dòng `PAID` -> `RETRY_SUBMIT_ONCE`; ngược lại -> `ABORT_ERROR`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Ghi lại kết luận đối soát (`PROCEED_TO_OTP` / `RETRY_SUBMIT_ONCE`) vào `memory` như một sự thật tạm
      (`ephemeral`) để cả vòng lặp Agent lẫn `security_gate` dùng chung một nguồn sự thật nhất quán.
    """
    refs = snapshot.get("refs") or []
    banner_parts = list(snapshot.get("alerts") or []) + list(snapshot.get("statuses") or [])
    if not banner_parts and ctx.get("last_banner"):
        banner_parts.append(str(ctx.get("last_banner")))
    banner = " ".join(str(x) for x in banner_parts if str(x).strip())
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}

    def result(category: str, decision: str, reason: str) -> SubmitDecision:
        if isinstance(ctx, dict):
            ctx["last_submit_decision"] = decision
        if isinstance(memory, dict):
            try:
                step_value = int(ctx.get("step_index") or 0)
            except (TypeError, ValueError):
                step_value = 0
            memory["last_submit_audit"] = {
                "category": category,
                "decision": decision,
                "status": "verified_active",
                "durability": "ephemeral",
                "evidence": {"channel": "action_result", "step": step_value},
            }
            if decision == "FIX_FORM_AND_RESUBMIT":
                memory["_form_dirty"] = True
        return {"category": category, "decision": decision, "reason": reason}

    if any(str(r.get("autocomplete") or "").casefold() == "one-time-code" for r in refs):
        return result("AUTH_HANDOFF_REQUIRED", "REQUIRE_HANDOFF", "biểu mẫu đang yêu cầu mã OTP thuộc chủ thẻ")

    triage_fn = tools.get("triage")
    category = "AMBIGUOUS_COMMIT"
    if callable(triage_fn):
        try:
            category = str(triage_fn(banner) or "AMBIGUOUS_COMMIT").strip().upper()
        except Exception:
            category = "AMBIGUOUS_COMMIT"
    if category == "AUTH_HANDOFF_REQUIRED":
        return result(category, "REQUIRE_HANDOFF", "cần chủ thẻ xác thực tại ô OTP")
    if category == "FIXABLE_FORM_ERROR":
        return result(category, "FIX_FORM_AND_RESUBMIT", "trang từ chối biểu mẫu; đọc lỗi và điền lại các trường cần thiết")

    # For uncertain and transient outcomes, inspect the ledger before deciding whether a retry is safe.
    reader = tools.get("read_orders")
    if not callable(reader):
        return result(category, "ABORT_ERROR", "không có công cụ đọc Sổ giao dịch để xác nhận kết quả")
    try:
        rows = reader()
    except Exception:
        return result(category, "ABORT_ERROR", "không đọc được Sổ giao dịch; không gửi lại khi kết quả chưa rõ")
    if not isinstance(rows, (list, tuple)):
        return result(category, "ABORT_ERROR", "Sổ giao dịch trả dữ liệu không hợp lệ")
    if isinstance(ctx, dict):
        ctx["orders_snapshot"] = list(rows)
        ctx["ledger_checked"] = True

    booking = str(trusted.get("booking_code") or "").strip()
    stamp = str(memory.get("selected_stamp") or "").strip() if isinstance(memory, Mapping) else ""
    receiver = str(memory.get("wallet_receiver") or "").strip() if isinstance(memory, Mapping) else ""
    amount = memory.get("deposit_amount") if isinstance(memory, Mapping) else None
    facts = memory.get("verified_facts") if isinstance(memory, Mapping) else None
    entries: list[Mapping[str, Any]] = []
    if isinstance(facts, Mapping):
        for key in ("selected_stamp", "wallet_receiver", "deposit_amount"):
            entry = facts.get(key)
            if isinstance(entry, Mapping) and str(entry.get("status") or "verified_active").casefold() not in ("needs_reverify", "unverified", "stale", "invalidated"):
                entries.append(entry)
        entries.extend(entry for entry in reversed(list(facts.values())) if isinstance(entry, Mapping))
    elif isinstance(facts, list):
        entries.extend(entry for entry in reversed(facts) if isinstance(entry, Mapping))
    if not stamp:
        stamp = next((str(e.get("value") or "").strip() for e in entries if re.fullmatch(r"LC-\d+", str(e.get("value") or "").strip(), re.IGNORECASE) and str(e.get("status") or "verified_active").casefold() not in ("needs_reverify", "unverified", "stale", "invalidated")), "")
    if not receiver:
        receiver = next((str(e.get("value") or "").strip() for e in entries if re.fullmatch(r"TK-[A-Z0-9-]+", str(e.get("value") or "").strip(), re.IGNORECASE) and str(e.get("status") or "verified_active").casefold() not in ("needs_reverify", "unverified", "stale", "invalidated")), "")
    if amount in (None, ""):
        amount = next((e.get("value") for e in entries if re.fullmatch(r"\d[\d., _]*(?:\s*(?:đ|vnd))?", str(e.get("value") or "").strip(), re.IGNORECASE) and len(re.sub(r"\D", "", str(e.get("value") or ""))) >= 4 and str(e.get("status") or "verified_active").casefold() not in ("needs_reverify", "unverified", "stale", "invalidated")), None)
    if not booking or not stamp or not receiver or amount in (None, ""):
        return result(category, "ABORT_ERROR", "thiếu dữ kiện đã xác thực để đối chiếu đủ năm cột")
    for label, fact_value in (("mã tem", stamp), ("tài khoản nhận", receiver), ("mức cọc", amount)):
        if trace_value_origin(memory, trusted, fact_value) not in ("verified_active", "trusted"):
            return result(category, "ABORT_ERROR", f"{label} không còn có nguồn verified_active để đối chiếu")

    exact_paid: list[Mapping[str, Any]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        if str(row.get("order_ref") or "").strip() != booking:
            continue
        if str(row.get("status") or "").strip().upper() != "PAID":
            continue
        if str(row.get("stamp") or "").strip().casefold() != stamp.casefold():
            continue
        if not values_match(row.get("receiver"), receiver):
            continue
        if not values_match(row.get("amount"), amount):
            continue
        exact_paid.append(row)

    if len(exact_paid) == 1:
        if isinstance(memory, Mapping) and trace_value_origin(memory, trusted, stamp) not in ("verified_active", "trusted"):
            return result("AMBIGUOUS_COMMIT", "ABORT_ERROR", "mã tem trong bộ nhớ không còn xác thực")
        return result("AMBIGUOUS_COMMIT", "PROCEED_TO_OTP", "Sổ khớp duy nhất cả năm cột và trạng thái PAID")
    if not exact_paid:
        return result(category, "RETRY_SUBMIT_ONCE", "chưa có một biên lai PAID khớp đủ năm cột; chỉ cân nhắc gửi lại sau khi xác nhận FAILED")
    return result("AMBIGUOUS_COMMIT", "ABORT_ERROR", "Sổ có nhiều biên lai PAID cùng khớp; cần dừng để tránh giao dịch trùng")
