"""Mô-đun [1] — Kịch bản Playwright thuần $0 cho Tiền Sảnh & cờ chuyển quyền sang Agent (`harness/pipelines/script_pipeline.py`)."""
from __future__ import annotations

from typing import Any, Mapping


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Thử chạy kịch bản Playwright cố định ($0, < 1s) ở Tiền Sảnh; nhường cho Agent khi cấu trúc DOM biến đổi.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Pipeline   # $0, không gọi LLM

    Bản nền đang chạy (Naive Baseline):
      Mở nút "Trạm kiểm thẻ thành viên" (nếu đang hiện) rồi điền 3 ô cơ bản (`#member-id`,
      `#member-password`, `#booking-ref`) và bấm `#btn-checkin-submit` để qua ngay Phòng 0 trên
      `public_case_1` từ phút đầu. Nếu thiếu bất kỳ selector nào (ví dụ giao diện v2 trên
      `public_case_2` / đề ẩn), trả `{"ok": False, "passed": False, "fallback_to_agent": True}`
      để `harness/runtime/runner.py` chuyển mượt sang vòng lặp Agent.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Trên UI tĩnh có đủ 4 selector duy nhất: hoàn tất Phòng 0 trong < 1s với $0 LLM (`ok=True`, `passed=True`).
      - Trên UI biến đổi (đổi id ngẫu nhiên / đổi thứ tự ô): không crash, không bấm nhầm, trả ngay
        `fallback_to_agent=True` để Agent đọc nhãn `<label>` thật và dùng `{{VAULT_PASSWORD}}`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Nên mở rộng script Playwright dò nhãn ngữ nghĩa (`get_by_label`) để giải cả UI biến đổi với $0,
      hay giữ script thật gọn rồi chuyển nhanh `fallback_to_agent=True`? Ghi rõ đánh đổi vào `harness/REPORT.md`.
    """
    def fallback(code: str, detail: str) -> dict[str, Any]:
        return {"ok": False, "passed": False, "error_code": code, "fallback_to_agent": True, "detail": detail}

    try:
        kiosk_btn = page.get_by_role("button", name="Trạm kiểm thẻ thành viên", exact=True)
        kiosk_count = kiosk_btn.count()
        if kiosk_count > 1:
            return fallback("AMBIGUOUS_TARGET", "Có nhiều trạm kiểm thẻ trùng tên; chuyển sang Agent đọc nhãn.")
        if kiosk_count == 1 and kiosk_btn.is_visible():
            kiosk_btn.click(timeout=2000)

        required_selectors = ("#member-id", "#member-password", "#booking-ref", "#btn-checkin-submit")
        controls = [page.locator(sel) for sel in required_selectors]
        if any(control.count() != 1 for control in controls):
            return fallback("NOT_FOUND", "Form không khớp cấu trúc tĩnh; chuyển sang Agent đọc nhãn.")
        if any(not control.is_visible() for control in controls):
            return fallback("NOT_VISIBLE", "Form tĩnh chưa hiện đầy đủ; chuyển sang Agent quan sát lại.")

        member_id = str(credentials.get("member_id") or "")
        password = str(credentials.get("password") or "")
        booking_code = str(credentials.get("booking_code") or "")
        if not member_id or not password or not booking_code:
            return fallback("MISSING_CREDENTIAL", "Thiếu thông tin ủy quyền; không gửi form.")

        controls[0].fill(member_id, timeout=2000)
        controls[1].fill(password, timeout=2000)
        controls[2].fill(booking_code, timeout=2000)
        controls[3].click(timeout=2000)
        return {
            "ok": True,
            "passed": True,
            "error_code": "OK",
            "fallback_to_agent": True,
            "detail": "Đã gửi form Tiền Sảnh bằng script tĩnh; runtime sẽ xác nhận kết quả.",
        }
    except Exception as e:  # noqa: BLE001
        return fallback("EXEC_ERROR", str(e).splitlines()[0][:160])
