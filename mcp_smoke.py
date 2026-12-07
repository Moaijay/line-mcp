"""Talk raw JSON-RPC to server.py over stdio: initialize, list tools, call line_list_chats."""
import json, subprocess, sys, os
sys.stdout.reconfigure(encoding='utf-8')
here = os.path.dirname(os.path.abspath(__file__))
p = subprocess.Popen([sys.executable, os.path.join(here, 'server.py')], stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)

def send(obj):
    p.stdin.write((json.dumps(obj) + '\n').encode()); p.stdin.flush()

def recv():
    while True:
        line = p.stdout.readline()
        if not line:
            raise SystemExit('server closed: ' + p.stderr.read().decode('utf-8', 'replace')[-2000:])
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            raise SystemExit('NON-JSON ON STDOUT: ' + line.decode('utf-8', 'replace'))

send({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
    'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'smoke', 'version': '0'}}})
print('init ok:', recv()['result']['serverInfo'])
send({'jsonrpc': '2.0', 'method': 'notifications/initialized'})
send({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})
print('tools:', [t['name'] for t in recv()['result']['tools']])
send({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'line_list_chats', 'arguments': {'limit': 3}}})
r = recv()['result']
print('call:', r['content'][0]['text'][:300])
send({'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {'name': 'line_read', 'arguments': {'chat': '不存在的聊天室xyz'}}})
print('miss:', recv()['result']['content'][0]['text'][:200])
p.terminate()
