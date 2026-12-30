import base64
import hashlib
import json
import logging
import os
import secrets
import sqlite3
import time
import wave
from contextlib import closing, contextmanager
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from time import perf_counter

from flask import Flask, Response, abort, g, request, stream_with_context
from waitress import serve
from werkzeug.exceptions import HTTPException

from engine import Engine, check_text

DATA = Path('/data')
ADMIN_FILE = DATA / 'admin.token'
app = Flask(__name__)
app.logger.setLevel(logging.INFO)
app.logger.propagate = False
app.config.update(MAX_CONTENT_LENGTH=2 * 1024 * 1024, MAX_FORM_PARTS=8)
app.json.ensure_ascii = False
os.umask(0o077)
if not ADMIN_FILE.exists():
    with ADMIN_FILE.open('x') as f:
        f.write('admin_' + secrets.token_urlsafe(32) + '\n')
admin_lock = Lock()
admin = ADMIN_FILE.read_text().strip()
if len(admin) < 12 or not admin.isascii():
    raise RuntimeError('管理员密钥文件损坏，请更换 /data/admin.token 后重启。')


def db():
    if 'db' not in g:
        g.db = sqlite3.connect(DATA / 'studio.sqlite3', isolation_level=None)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_):
    connection = g.pop('db', None)
    if connection is not None:
        connection.close()


@contextmanager
def write_transaction():
    with db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        yield connection


DAY_US = 86_400_000_000


def now_us():
    return time.time_ns() // 1000


def purge_expired():
    db().execute('DELETE FROM speech_cache WHERE expires_at<=?', (now_us(),))


def cleanup_loop():
    while True:
        time.sleep(60)
        try:
            with app.app_context():
                purge_expired()
        except sqlite3.Error:
            app.logger.exception('清理过期音频失败')


with app.app_context():
    db().executescript('''
        CREATE TABLE IF NOT EXISTS sessions (
            digest BLOB PRIMARY KEY, expires INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tokens (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, digest BLOB UNIQUE NOT NULL,
            prefix TEXT NOT NULL, created_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS voices (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, language TEXT NOT NULL,
            transcript TEXT NOT NULL, mtv BLOB NOT NULL
        );
        CREATE TABLE IF NOT EXISTS speech_cache (
            id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, voice TEXT NOT NULL,
            language TEXT NOT NULL, text TEXT NOT NULL, wav BLOB NOT NULL, expires_at INTEGER NOT NULL,
            UNIQUE(scope,voice,language,text)
        );
        CREATE INDEX IF NOT EXISTS speech_expiry ON speech_cache(expires_at);
    ''')
    purge_expired()
    # Keep old recordings playable until successful resynthesis or expiry.
    with write_transaction() as connection:
        version = connection.execute('PRAGMA user_version').fetchone()[0]
        if version == 0:
            connection.execute('ALTER TABLE speech_cache ADD COLUMN stale INTEGER NOT NULL DEFAULT 0')
        if version < 2:
            connection.execute("UPDATE speech_cache SET stale=1 WHERE language='zh' AND text GLOB '*[a-z]*'")
            connection.execute('PRAGMA user_version=2')

engine = Engine(Path('/models'))
builtins = {v['id']: v for v in engine.voices}
# add_voice, infer and remove_voice must run as one operation on the shared model.
inference = Lock()


def session_digest(token, key):
    # Bind sessions to the current login token, including changes made while offline.
    return hashlib.sha256(token.encode() + b'\0' + key.encode()).digest()


@app.post('/api/session')
def login():
    key = secrets.token_urlsafe(32)
    with write_transaction() as connection:
        connection.execute('DELETE FROM sessions WHERE expires<=unixepoch()')
        connection.execute('INSERT INTO sessions VALUES(?,unixepoch()+2592000)',
                           (session_digest(g.admin_token, key),))
    response = Response(status=204)
    response.set_cookie('neutts_session', key, max_age=2592000, path='/api/', httponly=True,
                        samesite='Strict', secure=request.is_secure)
    return response


@app.delete('/api/session')
def logout():
    key = request.cookies.get('neutts_session')
    if key:
        db().execute('DELETE FROM sessions WHERE digest=?', (session_digest(g.admin_token, key),))
    response = Response(status=204)
    response.delete_cookie('neutts_session', path='/api/')
    return response


@app.before_request
def authorize():
    if not request.path.startswith('/api/'):
        return
    auth = request.headers.get('Authorization', '')
    # Never accept ambient cookies alone: cross-origin forms cannot set Authorization.
    if auth == 'Session' and request.endpoint != 'login':
        key = request.cookies.get('neutts_session')
        with admin_lock:
            if key and db().execute('SELECT 1 FROM sessions WHERE digest=? AND expires>unixepoch()',
                                    (session_digest(admin, key),)).fetchone():
                g.scope = 'api:admin'
                g.admin_token = admin
                return
    scheme, _, token = auth.partition(' ')
    if scheme.lower() == 'bearer' and token and token.isascii():
        with admin_lock:
            if secrets.compare_digest(admin, token):
                g.scope = 'api:admin'
                g.admin_token = token
                return
        digest = hashlib.sha256(token.encode()).digest()
        row = db().execute('SELECT id FROM tokens WHERE digest=?', (digest,)).fetchone()
        if row:
            if request.endpoint in ('list_voices', 'tts'):
                g.scope = 'api:' + row['id']
                return
            abort(403, '此操作需要管理员 Token。')
    abort(401, '请提供有效的 Bearer Token。')


@app.after_request
def headers(response):
    response.headers.update({
        'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
        'Content-Security-Policy': "default-src 'self'; media-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        'Permissions-Policy': 'microphone=(self), camera=()',
    })
    if response.status_code == 401:
        response.headers['WWW-Authenticate'] = 'Bearer'
    return response


@app.errorhandler(HTTPException)
def api_error(exc):
    if exc.code == 413:
        return {'error': '上传内容不能超过 2 MiB。'}, 413
    if exc.code == 500:
        return {'error': '服务内部错误，请查看容器日志。'}, 500
    return {'error': exc.description}, exc.code


@app.errorhandler(ValueError)
def invalid_input(exc):
    return {'error': str(exc)}, 400


def field(key, limit, default=None):
    source = request.get_json() if request.is_json else request.form
    value = source.get(key, default) if isinstance(source, dict) else None
    if not isinstance(value, str) or not value.strip() or len(value) > limit or '\x00' in value:
        abort(400, f'{key} 必须为 1–{limit} 个字符。')
    try:
        value.encode('utf-8')
    except UnicodeEncodeError:
        abort(400, f'{key} 包含无效字符。')
    return value.strip()


@app.get('/')
def home():
    return app.send_static_file('index.html')


@app.get('/health')
def health():
    return {'status': 'ok'}


@app.put('/api/admin/token')
def change_admin_token():
    global admin
    body = request.get_json()
    if not isinstance(body, dict):
        abort(400, '请提供当前和新的登录 Token。')
    current, new = body.get('current'), body.get('new')
    if not isinstance(current, str) or not current.isascii() or not secrets.compare_digest(current, g.admin_token):
        abort(403, '当前登录 Token 不正确。')
    if not isinstance(new, str) or not 12 <= len(new) <= 128 or not all('!' <= c <= '~' for c in new):
        abort(400, '新 Token 必须为 12–128 个可见 ASCII 字符，不能包含空格。')
    if new.startswith('tts_') or secrets.compare_digest(new, current):
        abort(400, '新 Token 不能与当前 Token 相同，也不能以 tts_ 开头。')
    with admin_lock:
        if not secrets.compare_digest(admin, current):
            abort(401, '登录 Token 已更改，请重新登录。')
        # Replace on the same volume so a failed write leaves the old login usable.
        with TemporaryDirectory(dir=DATA) as directory:
            path = Path(directory) / 'admin.token'
            with path.open('x', encoding='ascii') as tmp:
                tmp.write(new + '\n')
                tmp.flush()
                os.fsync(tmp.fileno())
            with write_transaction() as connection:
                connection.execute('DELETE FROM sessions')
                os.replace(path, ADMIN_FILE)
                admin = new
    return '', 204


@app.get('/api/tokens')
def list_tokens():
    return [dict(row) for row in db().execute('SELECT id,name,prefix,created_at FROM tokens ORDER BY rowid DESC')]


@app.post('/api/tokens')
def create_token():
    name = field('name', 48)
    token = 'tts_' + secrets.token_urlsafe(32)
    token_id = secrets.token_hex(12)
    db().execute('INSERT INTO tokens(id,name,prefix,digest) VALUES(?,?,?,?)',
                 (token_id, name, token[:12], hashlib.sha256(token.encode()).digest()))
    return {'id': token_id, 'token': token}, 201


@app.delete('/api/tokens/<token_id>')
def revoke(token_id):
    with write_transaction() as connection:
        if not connection.execute('DELETE FROM tokens WHERE id=?', (token_id,)).rowcount:
            abort(404, 'Token 不存在。')
        connection.execute('DELETE FROM speech_cache WHERE scope=?', ('api:' + token_id,))
    return '', 204


@app.get('/api/voices')
def list_voices():
    rows = db().execute('SELECT id,name,language FROM voices ORDER BY rowid DESC')
    return [dict(row, builtin=False) for row in rows] + engine.voices


@app.post('/api/voices')
def clone():
    if request.form.get('consent') != 'true':
        abort(400, '请确认已取得声音使用授权。')
    name, transcript, language = field('name', 48), field('transcript', 500), field('language', 8)
    if 'audio' not in request.files:
        abort(400, '请提供录音。')
    voice_id = 'v_' + secrets.token_hex(12)
    with TemporaryDirectory() as temp:
        path = Path(temp) / 'voice.mtv'
        with inference:
            engine.clone(voice_id, request.files['audio'].read(), transcript, language, path)
        db().execute('INSERT INTO voices VALUES(?,?,?,?,?)',
                     (voice_id, name, language, transcript, path.read_bytes()))
    return {'id': voice_id, 'name': name, 'language': language, 'builtin': False}, 201


@app.route('/api/voices/<voice_id>', methods=['PATCH', 'DELETE'])
def edit_voice(voice_id):
    if voice_id in builtins:
        abort(403, '不能修改内置音色。')
    if request.method == 'DELETE':
        with write_transaction() as connection:
            result = connection.execute('DELETE FROM voices WHERE id=?', (voice_id,))
            connection.execute('DELETE FROM speech_cache WHERE voice=?', (voice_id,))
    else:
        result = db().execute('UPDATE voices SET name=? WHERE id=?', (field('name', 48), voice_id))
    if not result.rowcount:
        abort(404, '音色不存在。')
    return '', 204


CACHE_KEY = 'scope=? AND voice=? AND language=? AND text=? AND stale=0'


def renew(where, params):
    now = now_us()
    return db().execute(f'''UPDATE speech_cache SET expires_at=? WHERE {where} AND expires_at>?
                            RETURNING id,expires_at,wav''', (now + DAY_US, *params, now)).fetchone()


def store(key, wav):
    scope, voice_id, _, _ = key
    with write_transaction() as connection:
        if voice_id not in builtins and not connection.execute(
                'SELECT 1 FROM voices WHERE id=?', (voice_id,)).fetchone():
            abort(404, '音色不存在。')
        if scope not in ('studio', 'api:admin') and not connection.execute(
                'SELECT 1 FROM tokens WHERE id=?', (scope.removeprefix('api:'),)).fetchone():
            abort(401, '请提供有效的 Bearer Token。')
        # Under the inference lock, a conflicting row can only be stale or expired.
        return connection.execute('''INSERT OR REPLACE INTO speech_cache(scope,voice,language,text,wav,expires_at)
                                     VALUES(?,?,?,?,?,?)''', (*key, wav, now_us() + DAY_US)).lastrowid


@contextmanager
def voice_source(voice_id):
    if voice_id in builtins:
        yield None, None, builtins[voice_id]['language']
        return
    voice = db().execute('SELECT language,transcript,mtv FROM voices WHERE id=?', (voice_id,)).fetchone()
    if voice is None:
        abort(404, '音色不存在。')
    with TemporaryDirectory() as temp:
        path = Path(temp) / 'voice.mtv'
        path.write_bytes(voice['mtv'])
        yield path, voice['transcript'], voice['language']


@app.post('/api/tts')
def tts():
    return synthesize(g.scope)


@app.post('/api/speech')
def speech():
    return synthesize('studio')


NDJSON = 'application/x-ndjson'


def wav_response(wav, item_id=None):
    response = Response(wav, mimetype='audio/wav')
    if item_id is not None:
        response.headers['X-Speech-Id'] = str(item_id)
    return response


def log_speech(start, wav, wait=0, first=0):
    app.logger.info('cache=%s wait_ms=%.1f first_pcm_ms=%.1f total_ms=%.1f audio_ms=%.1f',
                    'miss' if first else 'hit', wait * 1000, first * 1000,
                    (perf_counter() - start) * 1000, (len(wav) - 44) / 48)


def generate(key, streaming, start):
    _, voice_id, language, text = key
    queued = perf_counter()
    with inference:
        wait = perf_counter() - queued
        hit = renew(CACHE_KEY, key)
        first = 0
        if hit:
            item_id, wav = hit['id'], hit['wav']
        else:
            output = BytesIO()
            with voice_source(voice_id) as source, wave.open(output, 'wb') as writer:
                writer.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
                with closing(engine.synthesize(voice_id, text, language, *source)) as chunks:
                    for chunk in chunks:
                        if not first:
                            first = perf_counter() - start
                        writer.writeframesraw(chunk)
                        if streaming:
                            yield chunk
            wav = output.getvalue()
            item_id = store(key, wav)
    log_speech(start, wav, wait, first)
    yield item_id, wav


def stream_lines(results):
    try:
        with closing(results):
            for result in results:
                if isinstance(result, bytes):
                    yield b'{"pcm":"' + base64.b64encode(result) + b'"}\n'
                else:
                    yield f'{{"done":{result[0]}}}\n'.encode()
    except (ValueError, HTTPException) as exc:
        message = exc.description if isinstance(exc, HTTPException) else str(exc)
    except Exception:
        app.logger.exception('流式合成失败')
        message = '服务内部错误，请查看容器日志。'
    else:
        return
    yield (json.dumps({'error': message}, ensure_ascii=False) + '\n').encode()


def synthesize(scope):
    start = perf_counter()
    voice_id, text = field('voice', 48), field('text', 300)
    voice = builtins.get(voice_id) or db().execute('SELECT language FROM voices WHERE id=?', (voice_id,)).fetchone()
    if voice is None:
        abort(404, '音色不存在。')
    language = field('language', 8, voice['language'])
    check_text(text, language)
    key = scope, voice_id, language, text
    studio = scope == 'studio'
    hit = renew(CACHE_KEY, key)
    if hit:
        item_id, wav = hit['id'], hit['wav']
        log_speech(start, wav)
    else:
        streaming = studio and request.headers.get('Accept') == NDJSON
        results = generate(key, streaming, start)
        if streaming:
            return Response(stream_with_context(stream_lines(results)), mimetype=NDJSON)
        (item_id, wav), = results
    return wav_response(wav, item_id if studio else None)


@app.get('/api/history')
def history():
    now = now_us()
    rows = db().execute('''SELECT id,voice,language,text,expires_at,(length(wav)-44)/48000.0 AS duration
                           FROM speech_cache WHERE scope='studio' AND expires_at>?
                           ORDER BY expires_at DESC,id DESC''', (now,))
    return {'now': now, 'items': [dict(row) for row in rows]}


@app.post('/api/history/<int:item_id>/play')
@app.get('/api/history/<int:item_id>/wav')
def replay(item_id):
    where = "scope='studio' AND id=?"
    if request.method == 'POST':
        row = renew(where, (str(item_id),))
    else:
        row = db().execute(f'SELECT wav FROM speech_cache WHERE {where} AND expires_at>?',
                           (str(item_id), now_us())).fetchone()
    if row is None:
        abort(404, '合成结果不存在或已过期。')
    return wav_response(row['wav'], item_id)


if __name__ == '__main__':
    Thread(target=cleanup_loop, daemon=True).start()
    # Compose exposes Waitress only on loopback. Accept only the proxy's TLS scheme.
    serve(app, host='0.0.0.0', port=8000, max_request_body_size=3 * 1024 * 1024,
          trusted_proxy='*', trusted_proxy_headers={'x-forwarded-proto'})
