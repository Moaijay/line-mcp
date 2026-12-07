"""MCP server: read and send LINE messages through the user's own LINE for Windows."""
from __future__ import annotations

import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mcp.server.mcpserver import MCPServer, Image  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

import line_core as lc  # noqa: E402

INSTRUCTIONS = """\
Operates the user's own LINE for Windows account (the messages are sent as the user).
Everything runs in the background: no mouse or keyboard input, and focus is returned to the user's window.

Format of message lines from line_read: '寄件人, 內容, 時間' for others in a group;
a line with no sender name is the user's own message (often ends with '已讀 N').
Date separators appear as their own line (e.g. '2026年12月2日').
Reply lines read '甲回覆乙的訊息。乙的原始訊息：…。回覆內容：…'.

Rules:
- Sending goes out as the user to real people. Before line_send_text or line_send_files to any chat other than
  'Keep筆記', show the user the exact recipient and content and get a yes, unless the user's own message already
  gave that exact content and that chat.
- Opening a chat with line_read or line_screenshot marks its messages as read (the other side sees 已讀).
  line_list_chats does not. Use line_list_chats first when the preview is enough.
- Chat names must match exactly; on a miss the error lists close names to choose from.
"""

mcp = MCPServer('line', instructions=INSTRUCTIONS)


def _err(e: Exception) -> str:
    return f'失敗：{e}'


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
def line_list_chats(query: str = '', limit: int = 40) -> str:
    """List LINE chats (name, member count, unread count, last-message preview, date) without opening any
    chat, so nothing gets marked as read. With query: searches chat names and message contents; results come
    in sections '聊天' (chat-name matches) and '訊息' (chats whose messages contain the query)."""
    try:
        with lc.Session() as s:
            if query:
                secs = s.search(query)
                s.clear_search()
                out = []
                for sec, items in secs.items():
                    out.append(f'## {sec}（{len(items)}）')
                    out += [f'- {n}' for n, _ in items[:limit]]
                return '\n'.join(out) if out else f'搜尋「{query}」沒有結果'
            rows = s.list_chats()[:limit]
            return '\n'.join(f'- {r}' for r in rows)
    except Exception as e:
        return _err(e)


@mcp.tool()
def line_read(chat: str, count: int = 40, older: int = 0) -> str:
    """Read the latest messages of one chat (exact chat name). count = how many lines to return from the end.
    older = how many rounds to scroll up first to load earlier history (each round about one screen or more).
    Marks the chat as read. Photos/videos/stickers show only as words like '照片'; use line_screenshot to see them."""
    try:
        with lc.Session() as s:
            c = s.chat(chat)
            if older > 0:
                c.load_older(older)
            msgs = c.messages()
            if older > 0 and not c.opened:
                c.scroll_to_bottom()
            msgs = msgs[-count:] if count > 0 else msgs
            return f'# {c.name}（{len(msgs)} 行）\n' + '\n'.join(msgs)
    except Exception as e:
        return _err(e)


@mcp.tool()
def line_screenshot(chat: str):
    """Capture the chat window of one chat (exact name) as an image, to see photos, stickers, and layout.
    Marks the chat as read."""
    try:
        with lc.Session() as s:
            c = s.chat(chat)
            img = c.screenshot()
            buf = io.BytesIO()
            img.save(buf, format='PNG')
            return Image(data=buf.getvalue(), format='png')
    except Exception as e:
        return _err(e)


@mcp.tool(annotations=ToolAnnotations(destructive_hint=True, open_world_hint=True))
def line_send_text(chat: str, text: str) -> str:
    """Send a text message as the user to one chat (exact name). Newlines are kept in one message.
    Confirm recipient and content with the user first unless the chat is 'Keep筆記'."""
    if not text.strip():
        return '失敗：訊息是空的'
    try:
        with lc.Session() as s:
            c = s.chat(chat)
            last = c.send_text(text)
            return f'已傳到「{c.name}」。聊天室最後一則：{last}'
    except Exception as e:
        return _err(e)


@mcp.tool(annotations=ToolAnnotations(destructive_hint=True, open_world_hint=True))
def line_send_files(chat: str, paths: list[str]) -> str:
    """Send local files as the user to one chat (exact name): photos go out as photos, videos as videos,
    anything else as a file. paths = absolute Windows paths, sent one by one in order.
    Confirm recipient and files with the user first unless the chat is 'Keep筆記'."""
    missing = [p for p in paths if not os.path.isfile(p)]
    if missing:
        return '失敗：找不到檔案 ' + '、'.join(missing)
    done, results = [], []
    try:
        with lc.Session() as s:
            c = s.chat(chat)
            for p in paths:
                last = c.send_file(p)
                done.append(p)
                results.append(f'- {os.path.basename(p)} → {last}')
            return f'已傳 {len(done)} 個檔案到「{c.name}」：\n' + '\n'.join(results)
    except Exception as e:
        sent = ('已傳成功的：' + '、'.join(os.path.basename(p) for p in done) + '。') if done else ''
        return _err(e) + ('\n' + sent if sent else '')


if __name__ == '__main__':
    mcp.run('stdio')
