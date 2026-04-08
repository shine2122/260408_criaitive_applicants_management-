import json
import re
import sys
from datetime import datetime

SESSION_FILES = [
    "C:/Users/5800x/.claude/projects/C--Users-5800x-Documents-Claude-CriAItiveLab-Education-applicants-management-21social-impact/1b7733b6-a843-435d-b61d-96f2da3bfffc.jsonl",
    "C:/Users/5800x/.claude/projects/C--Users-5800x-Documents-Claude-CriAItiveLab-Education-applicants-management-21social-impact/c0c5f629-1218-451e-9510-cc1a7f0f4857.jsonl",
]

IDE_PATTERNS = [
    r"<ide_opened_file>.*?</ide_opened_file>",
    r"<environment_details>.*?</environment_details>",
    r"<file-history-snapshot>.*?</file-history-snapshot>",
    r"<file_contents>.*?</file_contents>",
    r"<system-reminder>.*?</system-reminder>",
]

def strip_ide_metadata(text):
    for pat in IDE_PATTERNS:
        text = re.sub(pat, "", text, flags=re.DOTALL)
    return text.strip()

def extract_text_from_content(content):
    if isinstance(content, str):
        return strip_ide_metadata(content)
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(item.get("text", ""))
        return strip_ide_metadata("\n".join(parts))
    return ""

def extract_tool_use_question(content):
    """Find AskUserQuestion tool_use blocks and return the question text."""
    if not isinstance(content, list):
        return None
    for item in content:
        if isinstance(item, dict) and item.get("type") == "tool_use" and item.get("name") == "AskUserQuestion":
            inp = item.get("input", {})
            return inp.get("question") or inp.get("text") or str(inp)
    return None

def extract_tool_result_text(content):
    """Extract text from tool_result blocks."""
    if isinstance(content, str):
        return strip_ide_metadata(content)
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "tool_result":
                inner = item.get("content", "")
                if isinstance(inner, str):
                    parts.append(inner)
                elif isinstance(inner, list):
                    for sub in inner:
                        if isinstance(sub, dict) and sub.get("type") == "text":
                            parts.append(sub.get("text", ""))
        return strip_ide_metadata("\n".join(parts))
    return ""

def is_purely_tool_result(entry):
    """Return True if a user message is only tool results (no free text)."""
    msg = entry.get("message", {})
    content = msg.get("content", "")
    if isinstance(content, str):
        return False
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                t = item.get("text", "").strip()
                if t:
                    return False
        # all items are tool_result or other non-text
        return True
    return False

def format_ts(ts_str):
    if not ts_str:
        return "N/A"
    try:
        dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%d %H:%M:%S UTC")
    except Exception:
        return ts_str[:19]

def short_session(session_id):
    if not session_id:
        return "unknown"
    return session_id[:8]

def parse_file(path):
    entries = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return entries

def build_conversation(entries):
    """
    Build a list of exchange dicts:
      {timestamp, session_id, role, text, ask_question}
    """
    records = []
    for entry in entries:
        msg_type = entry.get("type")
        msg = entry.get("message", {})
        ts = entry.get("timestamp", "")
        session_id = entry.get("sessionId", "")
        role = msg.get("role", "")
        content = msg.get("content", "")

        if msg_type not in ("user", "assistant"):
            continue

        if msg_type == "user":
            # Check for AskUserQuestion tool_result answers
            tool_answer = extract_tool_result_text(content)
            free_text = extract_text_from_content(content)

            # Skip if purely tool results
            if is_purely_tool_result(entry):
                if tool_answer and len(tool_answer) >= 50:
                    records.append({
                        "ts": ts,
                        "session_id": session_id,
                        "role": "USER (answer)",
                        "text": tool_answer,
                    })
                continue

            if free_text and len(free_text) >= 50:
                records.append({
                    "ts": ts,
                    "session_id": session_id,
                    "role": "USER",
                    "text": free_text,
                })

        elif msg_type == "assistant":
            # Check for AskUserQuestion
            ask_q = extract_tool_use_question(content)
            main_text = extract_text_from_content(content)

            if ask_q and len(ask_q) >= 10:
                records.append({
                    "ts": ts,
                    "session_id": session_id,
                    "role": "ASSISTANT (question)",
                    "text": ask_q,
                })
            elif main_text and len(main_text) >= 50:
                records.append({
                    "ts": ts,
                    "session_id": session_id,
                    "role": "ASSISTANT",
                    "text": main_text,
                })

    return records

def print_log(records):
    i = 0
    while i < len(records):
        rec = records[i]
        role = rec["role"]

        # Try to pair USER with following ASSISTANT
        if role in ("USER", "USER (answer)"):
            print(f"[{format_ts(rec['ts'])}] [{short_session(rec['session_id'])}]")
            print(f"USER: {rec['text'][:400]}")
            # Look ahead for assistant response
            if i + 1 < len(records) and records[i+1]["role"] in ("ASSISTANT", "ASSISTANT (question)"):
                nxt = records[i+1]
                print(f"ASSISTANT: {nxt['text'][:300]}")
                i += 2
            else:
                i += 1
            print("---")
        elif role in ("ASSISTANT", "ASSISTANT (question)"):
            # Standalone assistant message (no preceding user)
            print(f"[{format_ts(rec['ts'])}] [{short_session(rec['session_id'])}]")
            print(f"ASSISTANT: {rec['text'][:300]}")
            print("---")
            i += 1
        else:
            i += 1

def main():
    all_records = []
    for path in SESSION_FILES:
        print(f"# Parsing: {path}", file=sys.stderr)
        try:
            entries = parse_file(path)
            print(f"#   Loaded {len(entries)} entries", file=sys.stderr)
            records = build_conversation(entries)
            print(f"#   Extracted {len(records)} records", file=sys.stderr)
            all_records.extend(records)
        except FileNotFoundError:
            print(f"#   ERROR: File not found", file=sys.stderr)

    # Sort by timestamp
    all_records.sort(key=lambda r: r["ts"] or "")

    print(f"\n{'='*70}")
    print(f"DEVLOG CONVERSATION EXTRACT — {len(all_records)} records total")
    print(f"{'='*70}\n")

    print_log(all_records)

if __name__ == "__main__":
    main()
