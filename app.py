import hashlib
import os
import secrets
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from flask import Flask, Response, abort, g, request
from waitress import serve
from werkzeug.exceptions import HTTPException

from engine import Engine

DATA = Path('/data')
ADMIN_FILE = DATA / 'admin.token'
app = Flask(__name__)
app.config.update(MAX_CONTENT_LENGTH=2 * 1024 * 1024, MAX_FORM_PARTS=8)
app.json.ensure_ascii = False
os.umask(0o077)
if not ADMIN_FILE.exists():
    with ADMIN_FILE.open('x') as f:
        f.write('admin_' + secrets.token_urlsafe(32) + '\n')
admin = ADMIN_FILE.read_text().strip()
if len(admin) < 32 or not admin.isascii():
    raise RuntimeError('管理员密钥文件损坏，请更换 /data/admin.token 后重启。')


def db():
    if 'db' not in g:
        g.db = sqlite3.connect(DATA / 'studio.sqlite3', isolation_level=None)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_):
    if 'db' in g:
        g.db.close()


with app.app_context():
    db().executescript('''
        CREATE TABLE IF NOT EXISTS tokens (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, digest BLOB UNIQUE NOT NULL,
            prefix TEXT NOT NULL, created_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE TABLE IF NOT EXISTS voices (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, language TEXT NOT NULL,
            transcript TEXT NOT NULL, mtv BLOB NOT NULL
        );
    ''')

engine = Engine(Path('/models'))
builtins = {v['id']: v for v in engine.voices}
# add_voice, infer and remove_voice must run as one operation on the shared model.
inference = Lock()


@app.before_request
def authorize():
    if not request.path.startswith('/api/'):
        return
    scheme, _, token = request.headers.get('Authorization', '').partition(' ')
    if scheme.lower() == 'bearer' and token and token.isascii():
        if secrets.compare_digest(admin, token):
            return
        digest = hashlib.sha256(token.encode()).digest()
        if db().execute('SELECT 1 FROM tokens WHERE digest=?', (digest,)).fetchone():
            if request.endpoint in ('list_voices', 'tts'):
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
    if not db().execute('DELETE FROM tokens WHERE id=?', (token_id,)).rowcount:
        abort(404, 'Token 不存在。')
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
        result = db().execute('DELETE FROM voices WHERE id=?', (voice_id,))
    else:
        result = db().execute('UPDATE voices SET name=? WHERE id=?', (field('name', 48), voice_id))
    if not result.rowcount:
        abort(404, '音色不存在。')
    return '', 204


@app.post('/api/tts')
def tts():
    voice_id, text = field('voice', 48), field('text', 300)
    voice = builtins.get(voice_id)
    with TemporaryDirectory() as temp:
        path = transcript = None
        if voice is None:
            voice = db().execute('SELECT language,transcript,mtv FROM voices WHERE id=?', (voice_id,)).fetchone()
            if voice is None:
                abort(404, '音色不存在。')
            transcript = voice['transcript']
            path = Path(temp) / 'voice.mtv'
            path.write_bytes(voice['mtv'])
        language = field('language', 8, voice['language'])
        with inference:
            wav = engine.synthesize(voice_id, text, language, path, transcript, voice['language'])
    return Response(wav, mimetype='audio/wav')


if __name__ == '__main__':
    serve(app, host='0.0.0.0', port=8000, max_request_body_size=3 * 1024 * 1024)
