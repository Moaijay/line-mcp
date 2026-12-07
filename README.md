# line-mcp

讓 Claude Code 用你自己的 LINE 電腦版讀訊息、傳訊息。全部在背景做：不動滑鼠鍵盤，焦點會還給你原本的視窗。

> **非官方工具。** 這不是 LINE 提供的功能，是去操作 LINE 電腦版的視窗。LINE 原則上不允許非官方的自動化，使用風險（包含帳號被限制）由使用者自行承擔。

## 需求
- Windows 10／11
- LINE 電腦版，已登入，**介面語言是繁體中文**（工具靠中文按鈕名稱找元件，例如「傳送檔案」「搜尋聊天和訊息」）
- Python 3.12
- Claude Code

## 安裝
```
pip install -r requirements.txt
claude mcp add --scope user line -- python C:\你放的位置\line-mcp\server.py
```
重開 Claude Code，輸入 `/mcp` 看到 `line` 就好了。

### 強烈建議：傳訊前一定要你按允許
Claude 傳出去的訊息是用你的名義。`hooks/line_send_ask.py` 會在每次傳文字或檔案前跳出確認視窗，顯示要傳給誰、傳什麼，你按允許才送出；就算 Claude Code 開著「略過權限」模式也一樣會跳。

在 `%USERPROFILE%\.claude\settings.json` 的 `hooks` 裡加上（路徑換成你的）：
```json
"PreToolUse": [
  {
    "matcher": "mcp__line__line_send_text|mcp__line__line_send_files",
    "hooks": [
      { "type": "command", "command": "python \"C:/你放的位置/line-mcp/hooks/line_send_ask.py\"", "timeout": 10 }
    ]
  }
]
```
已經有 `PreToolUse` 的話，把這一段加進原本的陣列裡，不要整段取代。設好後重開 Claude Code，請它傳一則訊息到「Keep筆記」，有跳出確認視窗就是成功。

## 工具
- `line_list_chats(query, limit)`：列聊天室（預覽、未讀數）。不開聊天室，不會已讀。給 query 時同時搜聊天室名稱和訊息內容。
- `line_read(chat, count, older)`：讀一個聊天室的訊息文字。**會已讀。** `older` 是往上捲幾輪載入舊訊息。
- `line_screenshot(chat)`：聊天視窗截圖，用來看照片、貼圖。**會已讀。**
- `line_send_text(chat, text)`：傳文字。
- `line_send_files(chat, paths)`：傳照片、影片、任何檔案，一個一個傳。

聊天室名稱要完全一致。找不到時錯誤訊息會列相近的名字。

## 做法（不干擾使用者）
- 不送真的滑鼠、鍵盤。填字用 LegacyIAccessible.SetValue，按鈕用 InvokePattern，Enter 用 PostMessage WM_KEYDOWN，關視窗用 PostMessage WM_SYSCOMMAND SC_CLOSE。
- 唯一還會搶焦點的動作：用 Invoke 打開一個還沒開著的聊天室（LINE 自己會把視窗拉到前面，約 10 毫秒後被搶回來）。
- LINE 搶到前景時，FocusGuard 執行緒每 10ms 把前景還給使用者原本的視窗。使用者原本就在 LINE 裡時不搶。
- 本工具開的聊天視窗放到最底層，呼叫結束就關掉。使用者自己開著的聊天視窗不動。
- 傳檔：用 Invoke 按「傳送檔案」，選檔視窗一出現就移到 (-32000,-32000)，填檔名欄（AutomationId 1148），再 PostMessage WM_COMMAND IDOK。

## 踩過的雷
- Qt 的 ValuePattern.SetValue 會先把焦點設到元件上，所以會搶前景。LegacyIAccessible.SetValue 不會。
- LINE 的 Win32 視窗類別是 `Qt663QWindowIcon`。主視窗、聊天視窗要用 UIA ClassName 分：`AllInOneWindow`、`ChatWindow`。
- PostMessage 送 Ctrl+V 沒用（修飾鍵狀態送不進去），所以傳檔不能走剪貼簿貼上。
- 選檔視窗的「開啟」SplitButton 用 Invoke 沒反應，要送 IDOK。
- 聊天視窗的 WM_CLOSE 不會關。要送 WM_SYSCOMMAND SC_CLOSE（不搶焦點）。Invoke「關閉視窗」按鈕也能關，但會搶焦點。
- uiautomation 的 Logger 會寫 stdout，會弄壞 MCP stdio。line_core.py 開頭已經把它關掉。
- 視窗縮小時 UIA 讀寫都還能用，但 PrintWindow 截不到圖。

## 做不到
- 鎖定畫面時能不能用：還沒測。
- 開不了「聊天列表裡還沒有的」對象（沒聊過天的好友）。
- 收到的檔案、照片不會下載，只能用截圖看。
- 傳不了貼圖。

## 測試
- `python selftest.py [list search read text files shot]`：只對「Keep筆記」（自己）測試，會真的傳幾則測試訊息到 Keep筆記。
- `python mcp_smoke.py`：用 stdio 直接跟 server.py 講 JSON-RPC。

## 授權
MIT，見 `LICENSE`。
