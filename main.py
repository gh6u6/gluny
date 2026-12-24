import os, json, time, html, re, sqlite3, secrets, threading, hmac, shutil
import urllib.request, urllib.parse
from email import message_from_bytes, policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_VERSION = '1.1.0'
NAME = 'Полка'
TOKEN = os.environ['BOT_TOKEN']
OWNER = os.environ.get('OWNER_ID', '')      # твой Telegram ID
CHANNEL = os.environ.get('CHANNEL_ID', '')  # ID канала, начинается с -100
PORT = int(os.environ.get('PORT', 8080))
MAX = 20 * 1024 * 1024
API = 'https://api.telegram.org'
sessions = {}
code = {'value': '', 'until': 0, 'tries': 0}

def db():
    c = sqlite3.connect('posts.db', timeout=10)
    c.execute('CREATE TABLE IF NOT EXISTS posts(id INTEGER PRIMARY KEY, date INTEGER, text TEXT, file_id TEXT, name TEXT, size INTEGER)')
    return c

def call(method, data, ctype='application/x-www-form-urlencoded'):
    req = urllib.request.Request(f'{API}/bot{TOKEN}/{method}', data, {'Content-Type': ctype})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.load(r)['result']

def tg(method, **params):
    return call(method, urllib.parse.urlencode(params).encode())

def upload(chat, name, blob, caption):
    b = secrets.token_hex(16)
    name = re.sub(r'[\r\n"]', '_', name)
    head = ''.join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in (('chat_id', chat), ('caption', caption[:1024])))
    head += f'--{b}\r\nContent-Disposition: form-data; name="document"; filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n'
    return call('sendDocument', head.encode() + blob + f'\r\n--{b}--\r\n'.encode(), f'multipart/form-data; boundary={b}')

def save(m):
    f, ext = None, ''
    for kind, e in (('document', ''), ('video', '.mp4'), ('audio', '.mp3'), ('voice', '.ogg'), ('animation', '.mp4')):
        if kind in m:
            f, ext = m[kind], e
            break
    if not f and 'photo' in m:
        f, ext = m['photo'][-1], '.jpg'
    text = m.get('text') or m.get('caption') or ''
    if not f and not text:
        return
    name = (f.get('file_name') or f"file_{m['message_id']}{ext}") if f else None
    c = db()
    with c:
        c.execute('REPLACE INTO posts VALUES(?,?,?,?,?,?)', (m['message_id'], m.get('date', int(time.time())), text,
                  f['file_id'] if f else None, name, f.get('file_size', 0) if f else 0))
    c.close()

def handle(u):
    post = u.get('channel_post') or u.get('edited_channel_post')
    if post:
        if str(post['chat']['id']) == CHANNEL:
            save(post)
        else:
            print('ID канала:', post['chat']['id'], flush=True)
        return
    m = u.get('message')
    if not m or m['chat']['type'] != 'private':
        return
    uid = str(m['from']['id'])
    if uid != OWNER:
        if not OWNER:
            tg('sendMessage', chat_id=uid, text=f'Твой ID: {uid}')
    elif m.get('text') in ('/start', '/code'):
        code.update(value=f'{secrets.randbelow(10**6):06d}', until=time.time() + 120, tries=0)
        tg('sendMessage', chat_id=uid, text=f"Код для входа: {code['value']}\nДействует 2 минуты.")

def bot():
    offset = 0
    while True:
        try:
            for u in tg('getUpdates', offset=offset, timeout=30, allowed_updates='["message","channel_post","edited_channel_post"]'):
                offset = u['update_id'] + 1
                handle(u)
        except Exception as e:
            print('Ошибка бота:', type(e).__name__, flush=True)
            time.sleep(5)

CSS = '''*{box-sizing:border-box}body{background:#000;color:#fff;font:16px system-ui,sans-serif;max-width:640px;margin:auto;padding:76px 10px 150px}
header,footer{position:fixed;left:0;right:0;max-width:640px;margin:auto;display:flex;gap:8px;padding:10px;background:#000}header{top:0}footer{bottom:0;flex-wrap:wrap}
input,textarea,select,button{font:inherit;color:#fff;background:#141414;border:0;border-radius:24px;padding:12px 16px}textarea{flex:1;min-width:0;resize:none}
.m{background:#1c1c1d;border-radius:18px;padding:10px 12px;margin:8px 0;overflow-wrap:anywhere;white-space:pre-wrap}.m img{max-width:100%;border-radius:12px;display:block}
.t{text-align:right;color:#888;font-size:12px}.d{width:max-content;margin:14px auto;background:#222;border-radius:14px;padding:4px 12px;font-size:14px}a{color:#6bf}
.c{max-width:300px;margin:20vh auto;text-align:center;display:flex;flex-direction:column;gap:12px}'''

def page(body):
    return f'<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{NAME}</title><style>{CSS}</style>{body}</html>'.encode()

def login(note=''):
    return page(f'<form class="c" method="post" action="/login"><h2>{NAME}</h2><div>Напиши боту /code и введи код</div>'
                f'<input name="code" inputmode="numeric" autocomplete="off" placeholder="000000"><button>Войти</button><div>{note}</div><small>v{APP_VERSION}</small></form>')

def fmt(t):
    return re.sub(r'(https?://[^\s<]+)', r'<a href="\1" target="_blank" rel="noreferrer">\1</a>', html.escape(t, quote=False).replace('"', '&quot;'))

def feed():
    c = db()
    rows = c.execute('SELECT * FROM posts ORDER BY id DESC LIMIT 300').fetchall()[::-1]
    c.close()
    out, day = [], ''
    for i, date, text, fid, name, size in rows:
        t = time.localtime(date)
        if day != (d := time.strftime('%d.%m.%Y', t)):
            day = d
            out.append(f'<div class="d">{d}</div>')
        body = ''
        if fid:
            if name.lower().endswith(('.jpg', '.jpeg', '.png', '.webp')):
                body += f'<img src="/f/{i}" loading="lazy" alt="">'
            body += f'<a href="/f/{i}" download="{html.escape(name)}">⬇ {html.escape(name)}</a> ({size / 1048576:.1f} МБ)\n'
        out.append(f'<div class="m">{body}{fmt(text)}<div class="t">{time.strftime("%H:%M", t)}</div></div>')
    return page(f'''<header><input id="q" placeholder="🔍 Поиск" style="flex:1;min-width:0"><form method="post" action="/logout"><button>Выйти</button></form></header>
<main>{''.join(out) or '<p>Пока пусто</p>'}</main>
<footer><form method="post" action="/send" enctype="multipart/form-data" style="display:contents">
<select name="to"><option value="channel">В канал</option><option value="bot">В бота</option></select><input type="file" name="file" style="flex:1;min-width:0">
<textarea name="text" rows="1" placeholder="Сообщение"></textarea><button>➤</button></form><small style="width:100%">v{APP_VERSION}</small></footer>
<script>q.oninput=()=>{{for(const e of document.querySelectorAll('.m'))e.hidden=!e.textContent.toLowerCase().includes(q.value.toLowerCase());
for(const e of document.querySelectorAll('.d'))e.hidden=!!q.value}};scrollTo(0,document.body.scrollHeight)</script>''')

class Web(BaseHTTPRequestHandler):
    def reply(self, status, body=b'', headers=()):
        self.send_response(status)
        for k, v in (('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store'), *headers):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def home(self, *headers):
        self.reply(303, headers=[('Location', '/'), *headers])

    def sid(self):
        m = re.search(r'sid=([\w-]+)', self.headers.get('Cookie', ''))
        s = m.group(1) if m else ''
        return s if sessions.get(s, 0) > time.time() else ''

    def do_POST(self):
        size = int(self.headers.get('Content-Length', 0))
        if self.path == '/login':
            form = urllib.parse.parse_qs(self.rfile.read(min(size, 100)).decode(errors='ignore'))
            code['tries'] += 1
            good = code['value'] and time.time() < code['until'] and code['tries'] <= 5
            if good and hmac.compare_digest(form.get('code', [''])[0].strip().encode(), code['value'].encode()):
                code['value'] = ''
                s = secrets.token_urlsafe(32)
                sessions[s] = time.time() + 3600
                return self.home(('Set-Cookie', f'sid={s}; HttpOnly; SameSite=Strict; Path=/'))
            return self.reply(200, login('Неверный или старый код'))
        if not self.sid():
            return self.home()
        if self.path == '/logout':
            sessions.pop(self.sid(), None)
            return self.home()
        if size > MAX:
            return self.reply(413, page('<p>Файл больше 20 МБ. <a href="/">Назад</a></p>'))
        msg = message_from_bytes(b'Content-Type: ' + self.headers['Content-Type'].encode() + b'\r\n\r\n' + self.rfile.read(size), policy=policy.HTTP)
        parts = {p.get_param('name', header='content-disposition'): p for p in msg.iter_parts()}
        text = (parts['text'].get_payload(decode=True) or b'').decode(errors='replace').strip()
        to = (parts['to'].get_payload(decode=True) or b'').decode()
        chat = OWNER if to == 'bot' else CHANNEL
        name = parts['file'].get_filename()
        try:
            sent = None
            if name:
                sent = upload(chat, name, parts['file'].get_payload(decode=True), text)
            elif text:
                sent = tg('sendMessage', chat_id=chat, text=text[:4096])
            if sent and chat == CHANNEL:
                save(sent)  # свои посты бот в обновлениях не получает
        except Exception:
            return self.reply(502, page('<p>Не отправилось. <a href="/">Назад</a></p>'))
        self.home()

    def do_GET(self):
        if not self.sid():
            return self.reply(200, login())
        if not self.path.startswith('/f/'):
            return self.reply(200, feed())
        c = db()
        row = c.execute('SELECT file_id,name FROM posts WHERE id=?', (self.path[3:],)).fetchone()
        c.close()
        if not row or not row[0]:
            return self.reply(404, page('Файл не найден'))
        try:
            path = tg('getFile', file_id=row[0])['file_path']
            src = urllib.request.urlopen(f'{API}/file/bot{TOKEN}/{urllib.parse.quote(path)}', timeout=60)
        except Exception:
            return self.reply(502, page('Не скачалось (возможно, файл больше 20 МБ)'))
        self.send_response(200)
        self.send_header('Content-Type', 'application/octet-stream')
        self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + urllib.parse.quote(row[1]))
        self.end_headers()
        with src:
            shutil.copyfileobj(src, self.wfile)

if __name__ == '__main__':
    db().close()
    tg('deleteWebhook')
    threading.Thread(target=bot, daemon=True).start()
    ThreadingHTTPServer(('0.0.0.0', PORT), Web).serve_forever()
