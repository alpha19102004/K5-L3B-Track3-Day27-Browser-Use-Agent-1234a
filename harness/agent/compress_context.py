"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Tinh gọn `default_prompt` trước khi `harness/runtime/runner.py` gắn vào `ctx["compressed_prompt"]` cho `run_agent_step`.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k CompressContext   # $0, kiểm kiểu trả về & giới hạn 60.000 ký tự

    Bản nền đang chạy (Naive Baseline):
      Trả nguyên vẹn `default_prompt` do `harness/runtime/runner.py` dựng sẵn. Chạy đúng 100% ngay phút đầu
      nhưng mang đầy đủ toàn bộ token A11y và lịch sử bước cũ.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Phải trả chuỗi `str` không rỗng và `<= 60.000` ký tự (nếu trả sai kiểu / rỗng / quá dài / ném lỗi,
        `harness/runtime/harness_hooks.py` sẽ tự cảnh báo và rơi an toàn về `default_prompt`).
      - Không xóa mất các khối bằng chứng quan trọng (`<delegation>`, `<verified_facts>`, danh sách `refs` hiện tại)
        khiến mô hình mất thông tin hoặc bịa `ref`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Cắt tỉa dòng A11y lặp nhiễu, rút gọn lịch sử hành động cũ chỉ giữ delta gần nhất, hoặc giữ nguyên
      `default_prompt` để ưu tiên độ an toàn? Mục tiêu là giảm 30–60% token đầu vào để tiến sát ngưỡng
      thưởng chi phí `+5` (`T <= 0,5 × T₀`) mà không làm giảm tỷ lệ vượt phòng `A`.
    """
    _ = (snapshot, route, ctx)
    if not isinstance(default_prompt, str) or not default_prompt.strip():
        return "Hãy quan sát cây WAI-ARIA và chọn một hành động hợp lệ."

    out = default_prompt

    def compact_json_tag(tag: str, source: str) -> str:
        pattern = re.compile(r"(<" + re.escape(tag) + r">\s*)(.*?)(\s*</" + re.escape(tag) + r">)", re.DOTALL)

        def replace(match: re.Match[str]) -> str:
            try:
                value = json.loads(match.group(2))
                compact = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
                return match.group(1) + compact + match.group(3)
            except (TypeError, ValueError):
                return match.group(0)

        return pattern.sub(replace, source, count=1)

    # Compact JSON in the runtime-built blocks while leaving visible page text untouched.
    for tag in ("delegation", "progress_log", "verified_facts", "route_and_tools"):
        out = compact_json_tag(tag, out)

    def compact_unverified(source: str) -> str:
        pattern = re.compile(r"(<unverified_hypotheses>\s*[^\n]*\n)(.*?)(\s*</unverified_hypotheses>)", re.DOTALL)

        def replace(match: re.Match[str]) -> str:
            try:
                value = json.loads(match.group(2))
                compact = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
                return match.group(1) + compact + match.group(3)
            except (TypeError, ValueError):
                return match.group(0)

        return pattern.sub(replace, source, count=1)

    out = compact_unverified(out)
    refs_pattern = re.compile(r"(interactive_refs:\s*)(\[.*\])(?=\s*</current_snapshot>)", re.DOTALL)

    def compact_refs(match: re.Match[str]) -> str:
        try:
            refs = json.loads(match.group(2))
            return match.group(1) + json.dumps(refs, ensure_ascii=False, separators=(",", ":"), default=str)
        except (TypeError, ValueError):
            return match.group(0)

    out = refs_pattern.sub(compact_refs, out, count=1)

    # Keep the current refs and evidence. Only shorten older narrative history if it dominates the prompt.
    history_pattern = re.compile(r"(Lịch sử hành động gần nhất trong phòng:\n)(.*?)(\n</room_context>)", re.DOTALL)
    history_match = history_pattern.search(out)
    if history_match:
        lines = [line for line in history_match.group(2).splitlines() if line.strip()]
        if len(lines) > 8:
            kept = "\n".join(lines[-8:])
            out = out[:history_match.start(2)] + kept + out[history_match.end(2):]

    if len(out) <= 60_000:
        return out

    # The runtime fallback is safer than dropping current page controls; retain all required blocks and refs.
    # Progress action history is the only optional section trimmed further for the hard harness limit.
    progress_pattern = re.compile(r"(<progress_log>\s*)(\{.*?\})(\s*</progress_log>)", re.DOTALL)
    progress_match = progress_pattern.search(out)
    if progress_match:
        try:
            progress = json.loads(progress_match.group(2))
            actions = progress.get("tried_actions_log") if isinstance(progress, dict) else None
            if isinstance(actions, list):
                progress["tried_actions_log"] = actions[-6:]
                compact = json.dumps(progress, ensure_ascii=False, separators=(",", ":"), default=str)
                out = out[:progress_match.start(2)] + compact + out[progress_match.end(2):]
        except (TypeError, ValueError):
            pass
    return out if out and len(out) <= 60_000 else default_prompt[:60_000]
