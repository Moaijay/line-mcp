"""Self test against the user's own Keep筆記 chat only. Run: python selftest.py"""
import os, sys, time
sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import win32gui
import server as srv

D = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'testdata')
os.makedirs(D, exist_ok=True)
if not os.path.exists(os.path.join(D, 'test.png')):
    from PIL import Image, ImageDraw
    im = Image.new('RGB', (400, 240), (40, 90, 160))
    ImageDraw.Draw(im).text((20, 100), 'Claude LINE test image', fill='white')
    im.save(os.path.join(D, 'test.png'))
if not os.path.exists(os.path.join(D, 'test.txt')):
    open(os.path.join(D, 'test.txt'), 'w', encoding='utf-8').write('LINE 檔案傳送測試\n')
if not os.path.exists(os.path.join(D, 'test.mp4')):
    import subprocess
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                    'testsrc=duration=3:size=320x240:rate=15', '-pix_fmt', 'yuv420p',
                    os.path.join(D, 'test.mp4')])
fg0 = win32gui.GetForegroundWindow()
steps = sys.argv[1:] or ['list', 'search', 'read', 'text', 'files', 'shot']

def chk(label, r):
    ok = win32gui.GetForegroundWindow() == fg0
    print(f'== {label} (focus kept: {ok})\n{r if isinstance(r, str) else type(r).__name__}\n')

t = time.time()
if 'list' in steps:
    chk('list', '\n'.join(srv.line_list_chats(limit=5).splitlines()[:5]))
if 'search' in steps:
    chk('search Keep', srv.line_list_chats(query='Keep'))
    chk('search miss', srv.line_read('Keep'))
if 'read' in steps:
    chk('read', srv.line_read('Keep筆記', count=5))
if 'text' in steps:
    chk('text', srv.line_send_text('Keep筆記', 'Claude 自動測試：文字\n第二行'))
if 'files' in steps:
    chk('files', srv.line_send_files('Keep筆記', [os.path.join(D, 'test.png'), os.path.join(D, 'test.mp4'), os.path.join(D, 'test.txt')]))
if 'shot' in steps:
    img = srv.line_screenshot('Keep筆記')
    if hasattr(img, 'data'):
        open(os.path.join(D, 'shot.png'), 'wb').write(img.data)
        chk('shot', 'saved shot.png')
    else:
        chk('shot', img)
print('total %.1fs' % (time.time() - t))
