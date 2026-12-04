import os
import json
import re
import datetime
import argparse
from pathlib import Path

# Thư mục log của Claude Code (mỗi file .jsonl = một session / conversation)
CLAUDE_LOG_DIR = r"C:\Users\Tuyen\.claude\projects\D--Data-AI-Code-remote-desktop"
output_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "conversations")

os.makedirs(output_dir, exist_ok=True)


def sanitize_filename(name):
    name = re.sub(r'[\\/*?:"<>|]', "", name).strip()
    return re.sub(r'\s+', "_", name)


def extract_text_from_content(content):
    """Trích xuất text từ message.content của Claude Code (list các block)."""
    if not content:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text" and block.get("text"):
                    parts.append(block["text"])
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts)
    return ""


def get_readable_text(log_path, dest_path):
    """Đọc file .jsonl của Claude Code và xuất ra định dạng text dễ đọc."""
    try:
        with open(log_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

        with open(dest_path, "w", encoding="utf-8") as out:
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue

                msg_type = data.get("type", "")
                timestamp = data.get("timestamp", "")
                session_id = data.get("sessionId", "")
                message = data.get("message", {}) or {}
                role = message.get("role", "")
                content = extract_text_from_content(message.get("content"))
                tool_calls = data.get("tool_calls", [])

                # Xác định đây là tin nhắn của user hay model (assistant)
                is_user = (
                    msg_type == "user"
                    or role == "user"
                    or data.get("origin", {}).get("kind") == "human"
                )
                is_model = (
                    msg_type == "assistant"
                    or role == "assistant"
                    or msg_type == "result"
                )

                if is_user and content:
                    out.write(f"========== USER ==========\n{content.strip()}\n\n")
                elif is_model and content:
                    out.write(f"========== MODEL ==========\n{content.strip()}\n\n")
                    if tool_calls:
                        for tc in tool_calls:
                            tc_name = tc.get("name") or tc.get("tool_name") or "tool"
                            out.write(f"[Action: {tc_name}]\n")
                            args = tc.get("args") or tc.get("arguments") or {}
                            if isinstance(args, str):
                                try:
                                    args = json.loads(args)
                                except Exception:
                                    args = {"raw": args}
                            if isinstance(args, dict):
                                for k, v in args.items():
                                    if len(str(v)) < 200:
                                        out.write(f"  {k}: {v}\n")
                                    else:
                                        out.write(f"  {k}: {str(v)[:200]}...\n")
                        out.write("\n")
    except Exception as e:
        print(f"Error formatting {log_path}: {e}")


def parse_iso_datetime(ts):
    """Chuyển timestamp ISO 8601 của Claude Code sang định dạng YYYY-MM-DD_HHMMSS (UTC+7)."""
    if not ts:
        return None
    try:
        clean = ts.strip()
        if clean.endswith("Z"):
            clean = clean[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(clean)
        if dt.tzinfo is not None:
            tz_vn = datetime.timezone(datetime.timedelta(hours=7))
            dt = dt.astimezone(tz_vn)
        else:
            dt = dt + datetime.timedelta(hours=7)
        return dt.strftime("%Y-%m-%d_%H%M%S")
    except Exception:
        try:
            dt = datetime.datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")
            dt = dt + datetime.timedelta(hours=7)
            return dt.strftime("%Y-%m-%d_%H%M%S")
        except Exception:
            return None


def process_conversation(log_path, session_id, filter_date=None):
    """Xử lý 1 file .jsonl (một conversation/session)."""
    if not os.path.exists(log_path) or os.path.getsize(log_path) == 0:
        return False

    # Đọc dòng đầu tiên để lấy timestamp và nội dung ban đầu
    first_user_content = ""
    first_timestamp = None
    with open(log_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if first_timestamp is None:
                first_timestamp = data.get("timestamp", "")
            msg_type = data.get("type", "")
            role = (data.get("message") or {}).get("role", "")
            is_user = (
                msg_type == "user"
                or role == "user"
                or data.get("origin", {}).get("kind") == "human"
            )
            if is_user and not first_user_content:
                content = extract_text_from_content((data.get("message") or {}).get("content"))
                first_user_content = content.strip()
                # Có đủ thông tin cần thiết, dừng sớm
                if first_timestamp:
                    break

    if not first_timestamp:
        return False

    date_str = parse_iso_datetime(first_timestamp) or "UNKNOWN_DATE"

    # Lọc theo ngày nếu chỉ định
    if filter_date:
        conv_date = date_str[:10] if date_str and date_str != "UNKNOWN_DATE" else None
        if conv_date != filter_date:
            return False

    # Lấy title từ nội dung user đầu tiên (giới hạn 40 ký tự)
    raw_title = first_user_content.strip()
    lines = [ln.strip() for ln in raw_title.splitlines() if ln.strip()]
    title = lines[0] if lines else ""
    title = title[:40]
    title = sanitize_filename(title)
    if not title:
        title = session_id or "unknown"

    filename = f"{date_str}_{title}.txt"
    dest_path = os.path.join(output_dir, filename)

    get_readable_text(log_path, dest_path)
    return True


def update_readme():
    files = [f for f in os.listdir(output_dir) if f.endswith(".txt")]
    files.sort()

    readme_path = os.path.join(output_dir, "README.md")
    with open(readme_path, "w", encoding="utf-8") as out:
        out.write("# Lịch sử trò chuyện (Conversation History)\n\n")
        out.write("Thư mục này chứa lịch sử tất cả các cuộc hội thoại giữa tôi và bạn từ trước đến nay, được xuất tự động dưới dạng tệp văn bản (`.txt`) để lưu trữ trong kho mã nguồn.\n\n")
        out.write("## Danh sách các cuộc hội thoại\n\n")
        out.write("| STT | Thời gian | Yêu cầu ban đầu | Tệp chi tiết |\n")
        out.write("| --- | --- | --- | --- |\n")

        for idx, fname in enumerate(files, 1):
            fpath = os.path.join(output_dir, fname)
            m = re.match(r"^(\d{4}-\d{2}-\d{2})_(\d{2})(\d{2})(\d{2})_", fname)
            if m:
                dt_str = f"{m.group(1)} {m.group(2)}:{m.group(3)}:{m.group(4)}"
            else:
                dt_str = ""

            initial_req = ""
            try:
                with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        line = line.strip()
                        if line.startswith("========== USER =========="):
                            continue
                        if line and not line.startswith("=="):
                            initial_req = line
                            break
            except Exception:
                pass
            if len(initial_req) > 80:
                initial_req = initial_req[:77] + "..."
            initial_req = initial_req.replace("|", "\\|")
            out.write(f"| {idx} | {dt_str} | {initial_req} | [{fname}]({fname}) |\n")
    print(f"Updated {readme_path} with {len(files)} entries.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Export Claude Code conversation logs to text files.")
    parser.add_argument("session_id", nargs="?", help="ID của 1 session cụ thể cần xuất (tên file .jsonl)")
    parser.add_argument("--date", help="Chỉ xuất conversations của ngày này (YYYY-MM-DD, theo múi giờ UTC+7)")
    parser.add_argument("--today", action="store_true", help="Xuất tất cả conversations của hôm nay (UTC+7)")
    args = parser.parse_args()

    filter_date = args.date
    if args.today:
        tz_vn = datetime.timezone(datetime.timedelta(hours=7))
        filter_date = datetime.datetime.now(tz_vn).strftime("%Y-%m-%d")

    count = 0
    if args.session_id:
        # Cho phép nhập với hoặc không có phần mở rộng .jsonl
        session_file = args.session_id
        if not session_file.endswith(".jsonl"):
            session_file += ".jsonl"
        log_path = os.path.join(CLAUDE_LOG_DIR, session_file)
        if os.path.isfile(log_path):
            if process_conversation(log_path, args.session_id, filter_date=filter_date):
                count += 1
        else:
            print(f"Session file {session_file} not found in {CLAUDE_LOG_DIR}.")
    else:
        if not os.path.isdir(CLAUDE_LOG_DIR):
            print(f"Thư mục log không tồn tại: {CLAUDE_LOG_DIR}")
        else:
            for item in os.listdir(CLAUDE_LOG_DIR):
                if item.endswith(".jsonl"):
                    log_path = os.path.join(CLAUDE_LOG_DIR, item)
                    session_id = item[:-6]  # bỏ .jsonl
                    if process_conversation(log_path, session_id, filter_date=filter_date):
                        count += 1

    update_readme()
    if filter_date:
        print(f"Done processing {count} conversations for {filter_date}.")
    else:
        print(f"Done processing {count} conversations.")