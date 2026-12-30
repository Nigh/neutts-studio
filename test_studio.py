"""Run inside a fresh image: docker run --rm -i --network none neutts-studio:local python - < test_studio.py"""
import base64
import io
import json
import secrets
import warnings
import wave
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

import numpy as np

from app import ADMIN_FILE, app, db, engine, generate, now_us, purge_expired
from engine import _chinese_parts

client = app.test_client()
root = {'Authorization': 'Bearer ' + ADMIN_FILE.read_text().strip()}
assert client.get('/api/voices').status_code == 401
assert client.get('/api/tokens', headers={'Authorization': 'Bearer bad'}).status_code == 401
created = client.post('/api/tokens', json={'name': 'test'}, headers=root).get_json()
user = {'Authorization': 'Bearer ' + created['token']}
assert created['token'] not in client.get('/api/tokens', headers=root).text
assert client.get('/api/tokens', headers=user).status_code == 403
assert client.post('/api/voices', headers=user).status_code == 403
old = ADMIN_FILE.read_text().strip()
session = {'Authorization': 'Session'}
assert client.post('/api/session', headers=user).status_code == 403
for _ in range(2):
    response = client.post('/api/session', headers=root, base_url='https://localhost')
    assert response.status_code == 204
    assert all(flag in response.headers['Set-Cookie'] for flag in ['HttpOnly', 'Secure', 'SameSite=Strict'])
    cookie = client.get_cookie('neutts_session', path='/api/')
    tokens = client.get('/api/tokens', headers=session).json
    assert [row['id'] for row in tokens] == [created['id']]
    assert client.get('/api/tokens').status_code == 401
    assert client.get('/api/tokens', headers=user).status_code == 403
    assert client.delete('/api/session', headers=session).status_code == 204
    client.set_cookie(cookie.key, cookie.value, path=cookie.path)
    assert client.get('/api/tokens', headers=session).status_code == 401
assert client.post('/api/session', headers=root).status_code == 204
replacement = secrets.token_hex(6)
change = {'current': old, 'new': replacement}
path = '/api/admin/token'
assert client.put(path, json=change).status_code == 401
assert client.put(path, headers=user, json=change).status_code == 403
assert client.put(path, headers=root, json={**change, 'current': 'wrong'}).status_code == 403
for invalid in [old, created['token'], 'a'*11, 'a'*129, ' ' + replacement, replacement + '\n', '中'*32]:
    assert client.put(path, headers=root, json={**change, 'new': invalid}).status_code == 400
with patch('app.os.replace', side_effect=OSError('disk full')):
    assert client.put(path, headers=root, json=change).status_code == 500
assert ADMIN_FILE.read_text().strip() == old
assert client.get('/api/tokens', headers=session).json == tokens
assert client.put(path, headers=session, json=change).status_code == 204
assert client.get('/api/tokens', headers=session).status_code == 401
assert client.get('/api/tokens', headers=root).status_code == 401
assert ADMIN_FILE.read_text().strip() == replacement and ADMIN_FILE.stat().st_mode & 0o777 == 0o600
root = {'Authorization': 'Bearer ' + replacement}
assert client.get('/api/tokens', headers=root).json == tokens
assert client.delete('/api/voices/mei', headers=root).status_code == 403
voices = client.get('/api/voices', headers=user).get_json()
assert {v['language'] for v in voices} == {'zh', 'en', 'fr', 'it', 'es', 'pt', 'de', 'ja', 'ko'}


def speak(voice, text):
    response = client.post('/api/tts', headers=user, json={'voice': voice, 'text': text})
    assert response.status_code == 200, response.get_json()
    with wave.open(io.BytesIO(response.data)) as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 24000)
        assert wav.getnframes() > 2400 and any(wav.readframes(wav.getnframes()))
    return response.data


stream = {**root, 'Accept': 'application/x-ndjson'}
for method, path in [('POST', 'speech'), ('GET', 'history'), ('GET', 'history/1/wav'), ('POST', 'history/1/play')]:
    for headers, status in [({}, 401), (user, 403)]:
        assert client.open('/api/' + path, method=method, headers=headers).status_code == status


def history():
    return app.test_client().get('/api/history', headers=root).json['items']


def cached(scope):
    with app.app_context():
        return [tuple(row) for row in db().execute('SELECT id,expires_at FROM speech_cache WHERE scope=?', (scope,))]


def request_speech(text, voice='mei', language='zh', headers=stream):
    return app.test_client().post('/api/speech', headers=headers, buffered=False,
                                  json={'voice': voice, 'text': text, 'language': language})


def complete(text, **kwargs):
    response = request_speech(text, headers=root, **kwargs)
    assert response.mimetype == 'audio/wav', response.data[:200]
    return int(response.headers['X-Speech-Id'])


def playback(item, play=False):
    path = f'/api/history/{item}/' + ('play' if play else 'wav')
    return app.test_client().open(path, method='POST' if play else 'GET', headers=root)


def expire(item, when):
    with app.app_context():
        db().execute('UPDATE speech_cache SET expires_at=? WHERE id=?', (when, item))


def unavailable(item):
    for play in (True, False):
        response = playback(item, play)
        assert response.status_code == 404 and response.json == {'error': '合成结果不存在或已过期。'}
    assert all(row['id'] != item for row in history())


user_scope = 'api:' + created['id']
payload = {'voice': 'mei', 'text': '你好。', 'scope': 'studio'}
for headers, scope in [(user, user_scope), (stream, 'api:admin')]:
    first = client.post('/api/tts', headers=headers, json=payload)
    assert first.mimetype == 'audio/wav' and 'X-Speech-Id' not in first.headers
    (item, deadline), = cached(scope)
    second = client.post('/api/tts', headers=headers, data={**payload, 'text': ' 你好。 ', 'language': 'zh'})
    assert second.data == first.data
    (same, renewed), = cached(scope)
    assert item == same and renewed > deadline
    unavailable(item)
assert history() == []
assert request_speech('测试。', language='bad').status_code == 400
assert request_speech('测试。', voice='missing').status_code == 404

# With this seed even pauses around GitHub leave the audio ending at 合.
tail = '欢迎体验最新的语音合成'
mixed = '这是 AI 使用 GitHub 项目完成的语音合成 K2 服务，' + tail
with patch.object(engine._tts, '_call_seed', return_value=2029914133):
    old_item = complete(mixed)
    ending, words = engine._tts.infer_with_words(tail, 'mei', 'zh')
    assert words[-1].text == 'cheng2.' and words[-1].end - words[-1].start >= 0.20
    assert playback(old_item).data.endswith(np.clip(ending * 32768, -32768, 32767).astype('<i2').tobytes())
assert _chinese_parts('使用Open AI合成。') == ('使用，Open AI，合成。',)
assert _chinese_parts('中文，Docker。AI和K2。') == ('中文，Docker。AI和K2。',)
with app.app_context():
    db().execute('UPDATE speech_cache SET stale=1 WHERE id=?', (old_item,))
assert playback(old_item).status_code == 200
new_item = complete(mixed)
assert new_item != old_item and complete(mixed) == new_item
assert history()[0]['text'] == mixed
expire(new_item, 0)

sentence = '早上好，今天阳光明媚。'
response = request_speech(sentence)
assert response.mimetype == 'application/x-ndjson'
lines = map(json.loads, response.response)
first = next(lines)
assert first['pcm'] and not history()
events = [first, *lines]
a = events[-1]['done']
assert len(events) > 2 and isinstance(a, int)
frames = b''.join(base64.b64decode(event['pcm']) for event in events[:-1])
wav = playback(a).data
with wave.open(io.BytesIO(wav)) as audio:
    assert audio.readframes(audio.getnframes()) == frames
assert history()[0]['duration'] == len(frames) / 48000
hit = request_speech(sentence)
assert hit.mimetype == 'audio/wav' and hit.data == wav and int(hit.headers['X-Speech-Id']) == a
assert len(history()) == 1

expire(a, now_us() + 60_000_000)
b = complete('再见。')
before = history()
assert [row['id'] for row in before] == [b, a]
assert playback(a).data == wav and history() == before
start = now_us()
assert playback(a, True).data == wav
end = now_us()
after = history()
assert [row['id'] for row in after] == [a, b]
assert start <= after[0]['expires_at'] - 86_400_000_000 <= end
assert after[1] == before[0]
expire(a, now_us())
unavailable(a)
fresh = complete(sentence)
assert fresh not in (a, b)
expire(b, 0)
with app.app_context():
    purge_expired()
assert [item for item, _ in cached('studio')] == [fresh]
assert complete(sentence, voice='haruka') != fresh
assert complete('Hello.', language='en') != complete('Hello.')

# Force both initial lookups to miss before either request can enter the model.
barrier = Barrier(2, timeout=5)


def simultaneous_miss(*args):
    barrier.wait()
    return generate(*args)


with patch.object(engine, 'synthesize', wraps=engine.synthesize) as infer, \
        patch('app.generate', simultaneous_miss), ThreadPoolExecutor(2) as pool:
    def concurrent_speech(_):
        response = request_speech('并发测试。')
        return [json.loads(line) for line in response.response]
    left, right = pool.map(concurrent_speech, range(2))
    assert left[-1]['done'] == right[-1]['done'] and min(len(left), len(right)) == 1
    assert infer.call_count == 1

before = history()
partial = request_speech('中断测试。')
assert json.loads(next(iter(partial.response)))['pcm']
with ThreadPoolExecutor(1) as pool:
    try:
        assert pool.submit(playback, fresh, True).result(timeout=2).status_code == 200
    finally:
        partial.close()
assert {row['id'] for row in history()} == {row['id'] for row in before}
complete('中断测试。')


def truncated(*args, **kwargs):
    yield np.ones(120, dtype=np.float32)
    warnings.warn('the audio stopped at the 30 s limit', UserWarning)


before = history()
with patch.object(engine._tts, 'infer_stream', truncated):
    pcm, error = map(json.loads, request_speech('截断测试。').response)
    assert pcm['pcm'] and error == {'error': '语音超过单次 30 秒上限，请分段合成。'}
with patch.object(engine._tts, 'infer_stream', lambda *args, **kwargs: (x for x in [np.array([])])):
    error, = map(json.loads, request_speech('空音频。').response)
    assert 'error' in error
with patch.object(engine._tts, 'infer_stream', side_effect=lambda *a, **kw: (np.ones(24000) for _ in range(16))):
    events = list(map(json.loads, request_speech('使用Docker测试，不能超过三十秒。').response))
    assert events[-1] == {'error': '语音超过单次 30 秒上限，请分段合成。'}
assert history() == before
print('OK: cache isolation, stream frames, sliding expiry, concurrency, cancellation and truncation')


text = '早上好，今天阳光明媚，适合去公园散步。我们一起出发吧。'
sample = speak('mei', text)
speak('haruka', 'こんにちは、いい天気ですね。')
form = {'name': '测试', 'language': 'zh', 'transcript': text}
assert client.post('/api/voices', headers=root, data=form).status_code == 400
form['consent'] = 'true'
for audio, status in [(b'not a recording', 400), (sample, 201)]:
    response = client.post('/api/voices', headers=root, data={**form, 'audio': (io.BytesIO(audio), 'voice.wav')})
    assert response.status_code == status, response.get_json()
voice = response.get_json()['id']
url = '/api/voices/' + voice
custom = complete('你好。', voice=voice)
assert client.patch(url, headers=user, json={'name': '禁止'}).status_code == 403
assert client.patch(url, headers=root, json={'name': '新音色'}).status_code == 204
assert any(v['id'] == voice and v['name'] == '新音色' for v in client.get('/api/voices', headers=user).get_json())
assert complete('你好。', voice=voice) == custom
speak(voice, '你好，欢迎使用语音合成。')
partial = request_speech('删除音色测试。', voice=voice)
events = map(json.loads, partial.response)
assert next(events)['pcm']
with ThreadPoolExecutor(1) as pool:
    assert pool.submit(lambda: app.test_client().delete(url, headers=root)).result(timeout=2).status_code == 204
tail = list(events)
assert tail[-1] == {'error': '音色不存在。'} and all('done' not in event for event in tail)
unavailable(custom)
with app.app_context():
    assert not db().execute('SELECT 1 FROM speech_cache WHERE voice=?', (voice,)).fetchone()
assert client.post('/api/tts', headers=user, json={'voice': voice, 'text': text}).status_code == 404
# A revocation during inference must win over a late cache insert.
original = engine.synthesize


def revoke_before_commit(*args):
    yield from original(*args)
    with ThreadPoolExecutor(1) as pool:
        revoked = pool.submit(lambda: app.test_client().delete('/api/tokens/' + created['id'], headers=root))
        assert revoked.result(timeout=2).status_code == 204


with patch.object(engine, 'synthesize', revoke_before_commit):
    assert client.post('/api/tts', headers=user, json={'voice': 'mei', 'text': '撤销。'}).status_code == 401
assert not cached(user_scope) and cached('api:admin')
assert client.post('/api/tts', headers=user, json={'voice': 'mei', 'text': text}).status_code == 401
print('OK: offline synthesis, cloning, voice management, token scopes and revocation')
