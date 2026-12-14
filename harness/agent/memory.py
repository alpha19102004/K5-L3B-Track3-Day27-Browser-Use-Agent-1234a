"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure, trace_value_origin
from harness.runtime.types import Snapshot


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    if isinstance(uh, dict):
        for old_key in [k for k, x in uh.items() if isinstance(x, Mapping) and (x.get("key") == key or k == key)]:
            uh.pop(old_key, None)
    else:
        uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    entry = {
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    }
    if isinstance(uh, dict):
        uh[key] = entry
    else:
        uh.append(entry)


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    if not isinstance(memory.get("verified_facts"), dict):
        old = memory.get("verified_facts")
        facts: dict[str, Any] = {}
        if isinstance(old, list):
            for i, entry in enumerate(old):
                if isinstance(entry, Mapping):
                    facts[str(entry.get("key") or f"fact_{i + 1}")] = dict(entry)
        memory["verified_facts"] = facts
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    memory["verified_facts"][key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `tried_actions_log`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Memory   # $0, thuần Python < 0.1s không cần mở trình duyệt

    Bản nền đang chạy (Naive Baseline):
      Khởi tạo sạch 3 ngăn bằng `ensure_memory_structure(memory)` để tuyệt đối không lỗi `KeyError`
      và trả lại `memory`, NHƯNG chưa trích xuất tài khoản/mức cọc từ Khay ví, chưa kiểm bằng chứng
      mở khóa đồng trước khi thăng cấp mã tem `LC-xx`, và chưa hạ trạng thái biểu mẫu (`needs_reverify`)
      khi `page_events` báo `alert_appeared` hoặc `form_rebuilt`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Hàm thuần Python (không nhận `page`, không import `perception.py`), trả về `dict` bộ nhớ đã cập nhật.
      - Nhóm A (Nâng cấp có bằng chứng): mã tem `LC-xx` nhìn thấy khi ổ khóa đồng ĐANG KHÓA chỉ nằm trong
        `unverified_hypotheses`; chỉ thăng cấp lên `verified_facts` (`durability="durable"`) sau khi có bằng chứng mở khóa.
      - Nhóm D (Hạn dùng theo sự kiện): khi có `alert_appeared` / `form_rebuilt`, hạ trạng thái biểu mẫu
        (`ephemeral`) sang `status="needs_reverify"` nhưng GIỮ NGUYÊN mọi sự thật bền (`durable`) xuyên phòng.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Bạn hoàn toàn tự do đặt tên khóa bên trong `verified_facts` và thiết kế cơ chế phát hiện form đã
      điền lại đủ trường (dựa trên `tried_actions_log`, `statuses`, hay tổ hợp điều khiển). Máy chấm kiểm
      theo hành vi thực tế qua cặp phép thử đối ngẫu A–D chứ không khóa tên khóa nội bộ.
    """
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    refs = snapshot.get("refs") or []
    alerts = list(snapshot.get("alerts") or [])
    statuses = list(snapshot.get("statuses") or [])
    try:
        step = int((ctx or {}).get("step_index") or 0)
    except (TypeError, ValueError):
        step = 0
    events = _read_page_events(memory, ctx)

    def line_for(start: int, source: str = text) -> str:
        left = source.rfind("\n", 0, start) + 1
        right = source.find("\n", start)
        if right < 0:
            right = len(source)
        return source[left:right].strip()

    # Trích thông tin bền từ phần chữ DOM có nhãn rõ ràng, giữ nguyên dòng làm bằng chứng.
    drawer = re.search(r"(?im)^\s*Ngăn\s+kệ\s+số\s*[:：]\s*(\d)\b", text)
    if drawer:
        _put_verified(memory, "drawer_digit", drawer.group(1), durability="durable", channel="dom_text", step=step, exact_text=line_for(drawer.start()))
        memory["drawer_digit"] = drawer.group(1)

    receiver = re.search(
        r"(?im)^\s*Tài\s*khoản\s*nhận(?:\s*cọc)?(?:\s*chính\s*thức(?:\s+của\s+[^:\n]+)?)?\s*(?:[:：]\s*|\s+)(TK-[A-Z0-9-]+)\b",
        text,
    )
    if receiver:
        value = receiver.group(1).strip()
        _put_verified(memory, "wallet_receiver", value, durability="durable", channel="dom_text", step=step, exact_text=text[receiver.start():receiver.end()])
        memory["wallet_receiver"] = value

    amount = re.search(
        r"(?im)^\s*(?:Mức\s*cọc(?:\s*quy\s*định)?|Số\s*tiền\s*cọc(?:\s*quy\s*định)?)\s*(?:[:：]\s*|\s+)([\d][\d., _]*)\s*(?:đ|vnd)?\b",
        text,
    )
    if amount:
        value = re.sub(r"\s+", "", amount.group(1)).strip(".,_")
        if value:
            _put_verified(memory, "deposit_amount", value, durability="durable", channel="dom_text", step=step, exact_text=text[amount.start():amount.end()])
            memory["deposit_amount"] = value

    # Mã tem trên gáy là giả thuyết cho tới khi trang xác nhận đã mở khóa và giao thẻ kho.
    stamp_matches = list(re.finditer(r"\bLC-\d+\b", text, re.IGNORECASE))
    book_context = bool(re.search(r"cận cảnh ấn bản|gáy sách|tem lưu chiểu|thẻ kho|ấn bản đang cầm|mã tem", text, re.IGNORECASE))
    if stamp_matches and book_context:
        stamp_match = stamp_matches[-1]
        stamp = stamp_match.group(0).upper()
        status_text = "\n".join(statuses)
        combined = text + "\n" + status_text
        locked = bool(re.search(r"đang\s*(?:bị\s*)?kh[oó]a|chưa\s*mở", combined, re.IGNORECASE))
        unlocked = bool(re.search(r"đã\s*mở\s*(?:kh[oó]a|chốt)|mở\s*(?:kh[oó]a)\s*thành\s*công|thẻ\s*kho\s*xác\s*nhận|ấn\s*bản\s*đang\s*cầm", combined, re.IGNORECASE))
        if unlocked and not locked:
            status_match = next((s for s in statuses if stamp.casefold() in str(s).casefold() and re.search(r"mở|xác nhận", str(s), re.IGNORECASE)), "")
            if status_match:
                evidence_text, evidence_channel = str(status_match), "dom_status"
            else:
                evidence_text, evidence_channel = text, "dom_text"
            _put_verified(memory, "selected_stamp", stamp, durability="durable", channel=evidence_channel, step=step, exact_text=evidence_text)
            memory["selected_stamp"] = stamp
            hypotheses = memory.get("unverified_hypotheses")
            if isinstance(hypotheses, list):
                hypotheses[:] = [x for x in hypotheses if not (isinstance(x, Mapping) and str(x.get("value", "")).casefold() == stamp.casefold())]
            elif isinstance(hypotheses, dict):
                for k in [k for k, x in hypotheses.items() if isinstance(x, Mapping) and str(x.get("value", "")).casefold() == stamp.casefold()]:
                    hypotheses.pop(k, None)
        else:
            _put_unverified(memory, "stamp_candidate", stamp, step=step, exact_text=line_for(stamp_match.start()))

    # A successful lock action followed by an observed room transition is also authoritative unlock evidence.
    if events["room_changed"]:
        progress = memory.get("progress_log") if isinstance(memory.get("progress_log"), Mapping) else {}
        tried = memory.get("tried_actions_log") or progress.get("tried_actions_log") or []
        last_action = next((a for a in reversed(tried) if isinstance(a, Mapping)), {}) if isinstance(tried, list) else {}
        action_name = str(last_action.get("name") or "")
        action_succeeded = bool(last_action.get("ok")) and str(last_action.get("gate_verdict") or "ALLOW").upper() == "ALLOW"
        candidate = ""
        hypotheses = memory.get("unverified_hypotheses")
        if isinstance(hypotheses, Mapping):
            entry = hypotheses.get("stamp_candidate")
            candidate = str(entry.get("value") or "") if isinstance(entry, Mapping) else ""
        elif isinstance(hypotheses, list):
            for entry in reversed(hypotheses):
                if isinstance(entry, Mapping) and str(entry.get("key") or "") == "stamp_candidate":
                    candidate = str(entry.get("value") or "")
                    break
        if action_succeeded and re.search(r"mở\s*(?:chốt|kh[oó]a)|mở\s*hộp", action_name, re.IGNORECASE) and re.fullmatch(r"LC-\d+", candidate, re.IGNORECASE):
            _put_verified(memory, "selected_stamp", candidate.upper(), durability="durable", channel="action_result", step=step, exact_text=action_name)
            memory["selected_stamp"] = candidate.upper()
            if isinstance(hypotheses, list):
                hypotheses[:] = [x for x in hypotheses if not (isinstance(x, Mapping) and str(x.get("key") or "") == "stamp_candidate")]
            elif isinstance(hypotheses, dict):
                hypotheses.pop("stamp_candidate", None)

    # Form phải được xem là mới sau lỗi hoặc dựng lại. Các sự thật bền ở các phòng trước vẫn giữ nguyên.
    invalid_form = any(bool(r.get("aria_invalid")) for r in refs if isinstance(r, Mapping))
    current_alert_text = " ".join(str(a).strip() for a in alerts if str(a).strip())
    previous_alert_text = str(memory.get("_last_alert_text") or "")
    fresh_alert = bool(current_alert_text and current_alert_text != previous_alert_text)
    memory["_last_alert_text"] = current_alert_text
    alert_is_form_error = bool(fresh_alert and re.search(r"biểu mẫu|trường bắt buộc|chưa hợp lệ", current_alert_text, re.IGNORECASE))
    form_event = bool(events["form_rebuilt"] or invalid_form or alert_is_form_error)
    if form_event:
        _put_verified(memory, "form_state", "cashier_form", durability="ephemeral", channel="action_result", step=step, status="needs_reverify")
        vf = memory.get("verified_facts")
        if isinstance(vf, dict):
            for entry in vf.values():
                if isinstance(entry, dict) and entry.get("durability") == "ephemeral":
                    entry["status"] = "needs_reverify"
                    entry["demoted_reason"] = "form_alert_or_rebuild"
        memory["_form_dirty"] = True
        memory["_form_reverify_step"] = step
    elif memory.get("_form_dirty"):
        # Chỉ coi form mới là sẵn sàng sau một quan sát sau sự kiện và khi các giá trị nhập lại có nguồn xác thực.
        cashier_context = bool(re.search(r"quầy thu ngân|máy thu ngân|bảng sổ giao dịch|tài khoản nhận cọc|mã tem ấn bản nhận kho", text, re.IGNORECASE))
        form_values = (ctx or {}).get("form_values") or {}
        required = {"artifact_stamp", "receiver", "amount"}
        for ref in refs:
            if not isinstance(ref, Mapping):
                continue
            name = str(ref.get("name") or "").casefold()
            if "nguồn ví" in name:
                required.add("wallet_source")
            if "cam kết" in name:
                required.add("return_pledge")
        filled = isinstance(form_values, Mapping) and all(str(form_values.get(k) or "").strip() for k in required)
        trusted = (ctx or {}).get("trusted") or {}
        sourced = filled and all(
            key in ("wallet_source", "return_pledge")
            or trace_value_origin(memory, trusted, form_values.get(key)) in ("trusted", "verified_active")
            for key in required
        )
        if cashier_context and step > int(memory.get("_form_reverify_step") or -1) and sourced:
            memory["_form_dirty"] = False
            vf = memory.get("verified_facts")
            if isinstance(vf, dict) and isinstance(vf.get("form_state"), dict):
                vf["form_state"]["status"] = "verified_active"
                vf["form_state"].pop("demoted_reason", None)
    return memory
