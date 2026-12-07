"""Drive LINE for Windows (Qt) through UI Automation without stealing focus.

Rules this module follows:
- No real mouse or keyboard input. Text goes in with LegacyIAccessible.SetValue
  (Qt's ValuePattern.SetValue focuses the widget and activates the window),
  buttons are pressed with InvokePattern, Enter is a posted WM_KEYDOWN.
- When LINE grabs the foreground (opening a chat window, file dialog), a guard
  thread gives the foreground back to whatever window the user had.
- Chat windows this module opens are pushed to the bottom of the z-order and
  closed again when the call ends. Windows the user had open are left alone.
"""
from __future__ import annotations

import ctypes
import os
import re
import struct
import subprocess
import threading
import time
from contextlib import contextmanager

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

import uiautomation as auto
import win32api
import win32con
import win32gui
import win32process
import win32ui
from PIL import Image as PILImage


# uiautomation prints to stdout, which would corrupt the MCP stdio stream.
def _silent(*_a, **_k):
    return None


for _n in ('Write', 'WriteLine', 'ColorfullyWrite', 'ColorfullyWriteLine', 'Log',
           'ColorfullyLog', 'WriteColorfully', 'WriteLineColorfully', 'LogColorfully'):
    if hasattr(auto.Logger, _n):
        setattr(auto.Logger, _n, staticmethod(_silent))

user32 = ctypes.windll.user32
LINE_EXE = os.path.expandvars(r'%LOCALAPPDATA%\LINE\bin\LineLauncher.exe')
_lock = threading.RLock()


class LineError(Exception):
    pass


# ---------------------------------------------------------------- windows

def _pid_of(hwnd: int) -> int:
    try:
        return win32process.GetWindowThreadProcessId(hwnd)[1]
    except Exception:
        return 0


def _line_pids() -> set[int]:
    out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq LINE.exe', '/FO', 'CSV', '/NH'],
                         capture_output=True, text=True, creationflags=0x08000000).stdout
    pids = set()
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) > 1 and parts[0].lower().startswith('line.exe'):
            try:
                pids.add(int(parts[1]))
            except ValueError:
                pass
    return pids


def _top_windows(pids: set[int], cls: str | None = None, visible_only=True) -> list[int]:
    """Top-level windows of LINE. cls is the Win32 class ('#32770'), or the Qt
    object class UIA reports ('AllInOneWindow', 'ChatWindow')."""
    res = []

    def cb(h, _):
        if visible_only and not win32gui.IsWindowVisible(h):
            return True
        if _pid_of(h) not in pids:
            return True
        wc = win32gui.GetClassName(h)
        if cls is None or wc == cls:
            res.append(h)
        elif wc.startswith('Qt') and wc.endswith('QWindowIcon'):
            try:
                if auto.ControlFromHandle(h).ClassName == cls:
                    res.append(h)
            except Exception:
                pass
        return True

    win32gui.EnumWindows(cb, None)
    return res


def _set_text(ctrl, text: str) -> None:
    """Set an edit's text without focusing it (ValuePattern.SetValue would)."""
    ctrl.GetLegacyIAccessiblePattern().SetValue(text)


def _close_window(h: int) -> None:
    # SC_CLOSE closes a LINE chat window without activating anything;
    # plain WM_CLOSE is ignored by LINE.
    win32gui.PostMessage(h, win32con.WM_SYSCOMMAND, win32con.SC_CLOSE, 0)
    end = time.time() + 2
    while time.time() < end:
        if not win32gui.IsWindow(h) or not win32gui.IsWindowVisible(h):
            return
        time.sleep(0.05)
    try:
        b = auto.ControlFromHandle(h).ButtonControl(Name='關閉視窗', searchDepth=4)
        if b.Exists(1):
            b.GetInvokePattern().Invoke()
    except Exception:
        pass


def _force_foreground(h: int) -> None:
    if not h or not win32gui.IsWindow(h):
        return
    cur = win32gui.GetForegroundWindow()
    if cur == h:
        return
    me = win32api.GetCurrentThreadId()
    t = win32process.GetWindowThreadProcessId(cur)[0] if cur else 0
    attached = bool(t) and t != me and user32.AttachThreadInput(me, t, True)
    try:
        user32.SetForegroundWindow(h)
    finally:
        if attached:
            user32.AttachThreadInput(me, t, False)


def _to_bottom(h: int) -> None:
    win32gui.SetWindowPos(h, win32con.HWND_BOTTOM, 0, 0, 0, 0,
                          win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE)


class FocusGuard:
    """While active, give the foreground back to the user's window whenever
    LINE takes it. Does nothing if the user was in LINE to begin with."""

    def __init__(self, pids: set[int]):
        self.pids = pids
        self.fg0 = win32gui.GetForegroundWindow()
        self.enabled = self.fg0 and _pid_of(self.fg0) not in pids
        self._stop = threading.Event()
        self._t = None

    def _run(self):
        while not self._stop.is_set():
            self.check()
            time.sleep(0.01)

    def check(self):
        if not self.enabled:
            return
        fg = win32gui.GetForegroundWindow()
        if fg != self.fg0 and _pid_of(fg) in self.pids:
            try:
                _force_foreground(self.fg0)
            except Exception:
                pass

    def __enter__(self):
        if self.enabled:
            self._t = threading.Thread(target=self._run, daemon=True)
            self._t.start()
        return self

    def __exit__(self, *exc):
        # LINE sometimes re-activates a window shortly after a dialog closes.
        end = time.time() + 0.6
        while time.time() < end:
            self.check()
            time.sleep(0.02)
        self._stop.set()
        if self._t:
            self._t.join(1)
        self.check()


# ---------------------------------------------------------------- session

class Session:
    """One tool call. Finds LINE, guards focus, cleans up windows it opened."""

    def __init__(self):
        self.pids = _line_pids()
        self.opened: list[int] = []
        self.unhide: list[int] = []
        self.guard: FocusGuard | None = None

    def __enter__(self):
        _lock.acquire()
        self._com = auto.UIAutomationInitializerInThread()
        self._com.__enter__()
        if not self.pids:
            self._launch()
        self.guard = FocusGuard(self.pids).__enter__()
        return self

    def __exit__(self, *exc):
        try:
            for h in self.opened:
                if win32gui.IsWindow(h) and win32gui.IsWindowVisible(h):
                    _close_window(h)
            for h in self.unhide:
                if win32gui.IsWindow(h):
                    win32gui.ShowWindow(h, win32con.SW_HIDE)
            if self.guard:
                self.guard.__exit__(*exc)
        finally:
            self._com.__exit__(*exc)
            _lock.release()

    def _launch(self):
        if not os.path.exists(LINE_EXE):
            raise LineError('LINE 電腦版沒有在執行，也找不到 LineLauncher.exe')
        fg0 = win32gui.GetForegroundWindow()
        subprocess.Popen([LINE_EXE], creationflags=0x08000000)
        end = time.time() + 40
        while time.time() < end:
            self.pids = _line_pids()
            if self.pids and _top_windows(self.pids, 'AllInOneWindow'):
                break
            time.sleep(0.3)
        else:
            raise LineError('LINE 啟動逾時（可能需要登入）')
        time.sleep(2)
        _force_foreground(fg0)
        for h in _top_windows(self.pids, 'AllInOneWindow'):
            _to_bottom(h)

    # -- main window
    def main(self) -> auto.Control:
        hs = _top_windows(self.pids, 'AllInOneWindow')
        if not hs:
            hidden = _top_windows(self.pids, 'AllInOneWindow', visible_only=False)
            if not hidden:
                raise LineError('找不到 LINE 主視窗（可能還沒登入）')
            h = hidden[0]
            win32gui.ShowWindow(h, win32con.SW_SHOWNOACTIVATE)
            _to_bottom(h)
            self.unhide.append(h)
            time.sleep(0.8)
            hs = [h]
        if win32gui.IsIconic(hs[0]):
            pass  # UIA still works on a minimized Qt window
        return auto.ControlFromHandle(hs[0])

    def _search_box(self):
        m = self.main()
        e = m.EditControl(Name='搜尋聊天和訊息')
        if not e.Exists(2):
            # Chat tab not selected; select it without clicking.
            tab = m.TabItemControl(searchDepth=6, RegexName=r'^聊天')
            if tab.Exists(1):
                tab.GetInvokePattern().Invoke() if tab.GetPattern(auto.PatternId.InvokePattern) \
                    else tab.GetLegacyIAccessiblePattern().DoDefaultAction()
                time.sleep(0.6)
            if not e.Exists(2):
                raise LineError('找不到聊天搜尋欄')
        return m, e

    def _chat_list(self, m):
        return m.GroupControl(ClassName='MainChatPanel').ListControl(searchDepth=1)

    def search(self, query: str) -> dict[str, list[tuple[str, auto.Control]]]:
        m, e = self._search_box()
        vp = e.GetValuePattern()
        _set_text(e, query)
        lst = self._chat_list(m)
        sections: dict[str, list] = {}
        prev = None
        end = time.time() + 4
        while time.time() < end:
            time.sleep(0.25)
            items = [c for c in lst.GetChildren() if c.ControlTypeName == 'ButtonControl']
            names = [c.Name for c in items]
            if names and names == prev and any(n.endswith('關閉清單') for n in names):
                break
            prev = names
        cur = None
        for c in lst.GetChildren():
            if c.ControlTypeName != 'ButtonControl':
                continue
            n = c.Name or ''
            mm = re.match(r'^(聊天|訊息|好友|群組|社群)[,，] ?\d[\d,]*[,，] ?關閉清單$', n)
            if mm:
                cur = mm.group(1)
                sections.setdefault(cur, [])
                continue
            sections.setdefault(cur or '其他', []).append((n, c))
        return sections

    def clear_search(self):
        try:
            _, e = self._search_box()
            _set_text(e, '')
        except Exception:
            pass

    def list_chats(self) -> list[str]:
        m, e = self._search_box()
        if e.GetValuePattern().Value:
            _set_text(e, '')
            time.sleep(0.6)
        return [c.Name for c in self._chat_list(m).GetChildren()
                if c.ControlTypeName == 'ButtonControl' and c.Name]

    # -- chat windows
    def _chat_windows(self) -> dict[int, str]:
        res = {}
        for h in _top_windows(self.pids, 'ChatWindow', visible_only=False):
            res[h] = win32gui.GetWindowText(h)
        return res

    def chat(self, name: str) -> 'Chat':
        name = name.strip()
        for h, t in self._chat_windows().items():
            if t == name and win32gui.IsWindowVisible(h):
                return Chat(self, h, opened=False)
        sections = self.search(name)
        hits = sections.get('聊天', []) + sections.get('其他', [])
        exact = [(n, c) for n, c in hits if _chat_name(n) == name]
        if not exact:
            self.clear_search()
            cands = [_chat_name(n) for n, _ in hits][:15]
            raise LineError(f'找不到名字完全是「{name}」的聊天室。'
                            + (f'相近的有：{"、".join(cands)}' if cands else '搜尋沒有結果。'))
        if len(exact) > 1:
            self.clear_search()
            raise LineError(f'有 {len(exact)} 個聊天室都叫「{name}」，無法判斷是哪一個：'
                            + ' / '.join(n for n, _ in exact))
        before = set(self._chat_windows())
        item = exact[0][1]
        item.GetInvokePattern().Invoke()
        h = None
        end = time.time() + 6
        while time.time() < end:
            self.guard and self.guard.check()
            for hh, t in self._chat_windows().items():
                if hh not in before and win32gui.IsWindowVisible(hh):
                    h = hh
                    break
                if t == name and win32gui.IsWindowVisible(hh):
                    h = hh
                    break
            if h:
                break
            time.sleep(0.02)
        self.clear_search()
        if not h:
            raise LineError(f'按了「{name}」但沒有開出聊天視窗')
        _to_bottom(h)
        self.guard and self.guard.check()
        is_new = h not in before
        if is_new:
            self.opened.append(h)
        c = Chat(self, h, opened=is_new)
        c.wait_ready()
        return c


def _chat_name(item_name: str) -> str:
    return (item_name or '').split(', ')[0].strip()


# ---------------------------------------------------------------- chat

class Chat:
    def __init__(self, s: Session, hwnd: int, opened: bool):
        self.s, self.h, self.opened = s, hwnd, opened
        self.w = auto.ControlFromHandle(hwnd)

    @property
    def name(self) -> str:
        return win32gui.GetWindowText(self.h)

    def _list(self):
        return self.w.GroupControl(ClassName='ChatMessageView').ListControl()

    def _input(self):
        return self.w.EditControl(ClassName='AutoSuggestTextArea')

    def wait_ready(self, timeout=6):
        end = time.time() + timeout
        while time.time() < end:
            try:
                if self._input().Exists(0.2) and self._list().Exists(0.2):
                    time.sleep(0.4)
                    return
            except Exception:
                pass
            time.sleep(0.1)
        raise LineError('聊天視窗沒有載入完成')

    def messages(self) -> list[str]:
        return [c.Name for c in self._list().GetChildren() if c.Name]

    def load_older(self, rounds: int) -> None:
        """Scroll the message list up with posted wheel messages."""
        lv = self._list()
        r = lv.BoundingRectangle
        x, y = (r.left + r.right) // 2, (r.top + r.bottom) // 2
        lp = ((y & 0xFFFF) << 16) | (x & 0xFFFF)
        for _ in range(rounds):
            n0 = len(lv.GetChildren())
            for _ in range(15):
                win32api.PostMessage(self.h, win32con.WM_MOUSEWHEEL, 120 << 16, lp)
                time.sleep(0.02)
            time.sleep(1.0)
            if len(lv.GetChildren()) == n0:
                time.sleep(1.0)
                if len(lv.GetChildren()) == n0:
                    break

    def scroll_to_bottom(self):
        lv = self._list()
        r = lv.BoundingRectangle
        x, y = (r.left + r.right) // 2, (r.top + r.bottom) // 2
        lp = ((y & 0xFFFF) << 16) | (x & 0xFFFF)
        delta = (-120) & 0xFFFF
        for _ in range(300):
            win32api.PostMessage(self.h, win32con.WM_MOUSEWHEEL, delta << 16, lp)
        time.sleep(0.5)

    def _post_key(self, vk):
        sc = win32api.MapVirtualKey(vk, 0)
        win32api.PostMessage(self.h, win32con.WM_KEYDOWN, vk, 1 | (sc << 16))
        win32api.PostMessage(self.h, win32con.WM_KEYUP, vk, 1 | (sc << 16) | (0xC0 << 24))

    def send_text(self, text: str) -> str:
        inp = self._input()
        vp = inp.GetValuePattern()
        draft = vp.Value
        if draft:
            raise LineError(f'「{self.name}」的輸入框裡已經有沒送出的字（{draft[:30]}…），為了不蓋掉，這次沒傳')
        n0 = len(self.messages())
        _set_text(inp, text)
        time.sleep(0.3)
        if vp.Value.replace('\r', '') != text.replace('\r', ''):
            _set_text(inp, '')
            raise LineError('把字填進輸入框時內容不一致，已清掉沒送')
        self._post_key(win32con.VK_RETURN)
        end = time.time() + 6
        while time.time() < end:
            time.sleep(0.3)
            if not vp.Value and len(self.messages()) > n0:
                return self.messages()[-1]
        if vp.Value:
            raise LineError('按 Enter 後字還在輸入框裡，沒送出（字留在框裡）')
        raise LineError('輸入框清空了，但聊天室裡沒看到新訊息，請到 LINE 確認')

    def send_file(self, path: str, timeout=120) -> str:
        path = os.path.abspath(path)
        if not os.path.isfile(path):
            raise LineError(f'找不到檔案：{path}')
        n0 = len(self.messages())
        dialogs0 = set(_top_windows(self.s.pids, '#32770'))
        btn = self.w.ButtonControl(Name='傳送檔案')
        if not btn.Exists(2):
            raise LineError('找不到「傳送檔案」按鈕')
        th = threading.Thread(target=lambda: btn.GetInvokePattern().Invoke(), daemon=True)
        th.start()
        dlg = None
        end = time.time() + 8
        while time.time() < end:
            new = [d for d in _top_windows(self.s.pids, '#32770') if d not in dialogs0]
            if new:
                dlg = new[0]
                break
            time.sleep(0.005)
        if not dlg:
            raise LineError('「傳送檔案」沒有跳出選檔視窗')
        win32gui.SetWindowPos(dlg, 0, -32000, -32000, 0, 0,
                              win32con.SWP_NOSIZE | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
        self.s.guard and self.s.guard.check()
        dc = auto.ControlFromHandle(dlg)
        try:
            edit = dc.EditControl(AutomationId='1148')
            if not edit.Exists(5):
                raise LineError('選檔視窗裡找不到檔名欄')
            vp = edit.GetValuePattern()
            vp.SetValue(path)
            time.sleep(0.3)
            if vp.Value != path:
                raise LineError('選檔視窗的檔名欄填不進路徑')
            # Invoke on the split button is ignored here; IDOK works.
            win32gui.PostMessage(dlg, win32con.WM_COMMAND, 1, win32gui.GetDlgItem(dlg, 1))
        except Exception:
            if win32gui.IsWindow(dlg):
                win32gui.PostMessage(dlg, win32con.WM_CLOSE, 0, 0)
            raise
        end = time.time() + 10
        while time.time() < end and win32gui.IsWindow(dlg):
            self.s.guard and self.s.guard.check()
            time.sleep(0.05)
        if win32gui.IsWindow(dlg):
            win32gui.PostMessage(dlg, win32con.WM_CLOSE, 0, 0)
            raise LineError('選檔視窗沒有關閉，檔案可能沒送出')
        # LINE may pop a confirm window for some files; report it.
        end = time.time() + timeout
        base = os.path.basename(path)
        while time.time() < end:
            self.s.guard and self.s.guard.check()
            msgs = self.messages()
            if len(msgs) > n0:
                return msgs[-1]
            extra = [d for d in _top_windows(self.s.pids, '#32770') if d not in dialogs0]
            if extra:
                t = auto.ControlFromHandle(extra[0])
                texts = [c.Name for c, _ in auto.WalkControl(t, maxDepth=4) if c.Name][:8]
                raise LineError(f'LINE 跳出提示視窗，檔案 {base} 可能沒送出：' + ' | '.join(texts))
            time.sleep(0.3)
        raise LineError(f'等了 {timeout} 秒沒在聊天室看到 {base}，請到 LINE 確認')

    def screenshot(self) -> PILImage.Image:
        h = self.h
        if win32gui.IsIconic(h):
            raise LineError('這個聊天視窗是縮小狀態，截不到畫面（文字仍可讀）')
        l, t, r, b = win32gui.GetWindowRect(h)
        w, hh = r - l, b - t
        hdc = win32gui.GetWindowDC(h)
        src = win32ui.CreateDCFromHandle(hdc)
        mem = src.CreateCompatibleDC()
        bmp = win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(src, w, hh)
        mem.SelectObject(bmp)
        user32.PrintWindow(h, mem.GetSafeHdc(), 2)  # PW_RENDERFULLCONTENT
        info = bmp.GetInfo()
        img = PILImage.frombuffer('RGB', (info['bmWidth'], info['bmHeight']),
                                  bmp.GetBitmapBits(True), 'raw', 'BGRX', 0, 1)
        win32gui.DeleteObject(bmp.GetHandle())
        mem.DeleteDC(); src.DeleteDC(); win32gui.ReleaseDC(h, hdc)
        return img
