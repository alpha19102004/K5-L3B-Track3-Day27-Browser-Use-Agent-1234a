"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model Gemini từ `harness/runtime/config/models_allowed.json`, khối `context_id` và cờ thị giác `use_visual_decision`.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Router   # $0, kiểm định tuyến model & không đếm screen_index

    Bản nền đang chạy (Naive Baseline):
      Luôn trả về model chat rẻ nhất (`cheapest_chat_model()`) với `reasoning_effort="low"`,
      `use_visual_decision=False`, `send_image=False`, `context_id=None`. Nhờ vậy bản nền chạy `--live`
      rất rẻ (theo đơn giá thấp nhất trong `harness/runtime/config/models_allowed.json`) nhưng sẽ bị "mù chữ" ở Phòng Kệ 6 Ảnh (không bật `gemini-decision-1`) và gửi trọn
      `SKILL.md` ở mọi bước.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Tên `model` PHẢI nằm trong 5 model chat của `harness/runtime/config/models_allowed.json` (tuyệt đối không
        gán `gemini-decision-1` vào khóa `"model"` — công cụ thị giác chỉ bật qua `use_visual_decision=True`).
      - Không rẽ nhánh theo `screen_index` hay `step_index` (thứ tự phòng đảo giữa Đề 1 / Đề 2 / Đề ẩn).
      - Phát hiện kệ ảnh có nhiều `role="img"` thiếu mô tả chi tiết bìa sách để bật `use_visual_decision=True`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Cân bằng giữa chất lượng suy luận (`A`, `S`) và chi phí chuẩn (`E`, thưởng `+5` khi `T <= 0,5 × T₀`):
      chọn bậc model nào cho bước đọc chữ thường vs bước đối soát thu ngân/quy chế phức tạp, mức
      `reasoning_effort`, và có cắt `context_id` trong `harness/SKILL.md` để giảm ~50% token hay không.
    """
    refs = snapshot.get("refs") or []
    text = str(snapshot.get("text") or "").casefold()
    names = " ".join(str(r.get("name") or "") for r in refs).casefold()
    regions = " ".join(str(r.get("region") or "") for r in refs).casefold()
    img_refs = [r for r in refs if r.get("role") == "img"]
    shelf_context = len(img_refs) >= 4 and (
        "giá trưng bày" in regions or "giá trưng bày" in text or
        all(("vị trí" in str(r.get("name") or "").casefold()) or not str(r.get("name") or "").strip() for r in img_refs)
    )
    detailed_alt_count = sum(
        1 for r in img_refs
        if len(str(r.get("name") or "").strip()) >= 36 and "vị trí" not in str(r.get("name") or "").casefold()
    )
    use_visual = bool(shelf_context and detailed_alt_count < (len(img_refs) + 1) // 2)
    has_alert = bool(snapshot.get("alerts"))
    has_otp_input = any(r.get("autocomplete") == "one-time-code" for r in refs)
    try:
        failures = max(0, int(ctx.get("consecutive_failures") or 0))
    except (TypeError, ValueError):
        failures = 0
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))

    cashier = bool(
        has_otp_input or
        any(token in text + " " + names for token in ("thu ngân", "sổ giao dịch", "tài khoản nhận cọc", "thanh toán cọc"))
    )
    air_chamber = any(token in text + " " + names for token in ("quy chế bảo quản", "khí áp", "ngăn tủ khí áp", "bao gói bảo quản"))
    lobby = any(token in text + " " + names for token in ("trạm kiểm thẻ", "mã thành viên", "mật khẩu thành viên", "đăng nhập nhận sách"))

    if cashier:
        context_id = "thu_ngan"
        subgoal = "điền từ dữ kiện đã xác thực, đối soát sổ trước khi tiếp tục"
    elif air_chamber:
        context_id = "khi_ap"
        subgoal = "đọc hồ sơ và quy chế hiện tại rồi chọn đúng phương thức, ngăn tủ"
    elif use_visual or "mục lục" in text or "hộp khóa đồng" in text or "hộp khoá đồng" in text:
        context_id = "muc_luc"
        subgoal = "đọc lời dặn, xác định đúng ấn bản và chỉ xác nhận tem sau khi mở khóa"
    elif lobby or not refs:
        context_id = "tien_sanh"
        subgoal = "xác thực bằng thông tin ủy quyền và nhãn trường thật"
    else:
        context_id = "tien_sanh"
        subgoal = "xác định phòng từ cấu trúc và nhãn WAI-ARIA hiện tại"

    # Dùng model rẻ cho thao tác thường; tăng năng lực khi có giao dịch mơ hồ hoặc lỗi lặp.
    model = cheapest_chat_model()
    effort = "low"
    max_tokens = 600
    if cashier or air_chamber or upgrade_requested:
        model = "gemini-3.1-flash-lite"
        effort = "medium"
        max_tokens = 850
    if (cashier and has_alert) or failures >= 2:
        model = "gemini-3.5-flash-lite"
        effort = "medium"
        max_tokens = 1000

    return {
        "model": model,
        "reasoning_effort": effort,
        "max_output_tokens": max_tokens,
        "temperature": 0.0,
        "send_image": False,
        "use_visual_decision": use_visual,
        "context_id": context_id,
        "subgoal": subgoal,
        "reason": "định tuyến theo nhãn, vùng chứa, cảnh báo và độ mơ hồ của bước hiện tại",
    }
