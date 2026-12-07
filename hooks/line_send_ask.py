# PreToolUse hook: every LINE send (text or files) stops for the user's own approval,
# even in bypass-permissions mode. The prompt shows the chat and what would be sent.
import json, sys

try:
    data = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
except Exception:
    data = {}

tool = data.get("tool_name", "")
inp = data.get("tool_input", {}) or {}
chat = inp.get("chat") or inp.get("name") or inp.get("to") or "（沒寫）"

if tool.endswith("line_send_files"):
    files = inp.get("files") or inp.get("paths") or inp.get("file_paths") or inp.get("path") or []
    if isinstance(files, str):
        files = [files]
    what = "檔案：" + "、".join(str(f) for f in files)
else:
    what = "文字：" + str(inp.get("text") or inp.get("message") or "")

extra = {k: v for k, v in inp.items() if k not in ("chat", "name", "to", "files", "paths", "file_paths", "path", "text", "message")}
reason = f"要用你的 LINE 傳給「{chat}」\n{what}"
if extra:
    reason += "\n其他參數：" + json.dumps(extra, ensure_ascii=False)

print(json.dumps({
    "hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "ask",
        "permissionDecisionReason": reason,
    }
}, ensure_ascii=True))
