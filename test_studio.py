"""Run inside a fresh image: docker run --rm -i --network none neutts-studio:local python - < test_studio.py"""
import io
import wave

from app import ADMIN_FILE, app

client = app.test_client()
root = {'Authorization': 'Bearer ' + ADMIN_FILE.read_text().strip()}
assert client.get('/api/voices').status_code == 401
assert client.get('/api/tokens', headers={'Authorization': 'Bearer bad'}).status_code == 401
created = client.post('/api/tokens', json={'name': 'test'}, headers=root).get_json()
user = {'Authorization': 'Bearer ' + created['token']}
assert created['token'] not in client.get('/api/tokens', headers=root).text
assert client.get('/api/tokens', headers=user).status_code == 403
assert client.post('/api/voices', headers=user).status_code == 403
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
assert client.patch(url, headers=user, json={'name': '禁止'}).status_code == 403
assert client.patch(url, headers=root, json={'name': '新音色'}).status_code == 204
assert any(v['id'] == voice and v['name'] == '新音色' for v in client.get('/api/voices', headers=user).get_json())
speak(voice, '你好，欢迎使用语音合成。')
assert client.delete(url, headers=root).status_code == 204
assert client.post('/api/tts', headers=user, json={'voice': voice, 'text': text}).status_code == 404
assert client.delete('/api/tokens/' + created['id'], headers=root).status_code == 204
assert client.post('/api/tts', headers=user, json={'voice': 'mei', 'text': text}).status_code == 401
print('OK: offline synthesis, cloning, voice management, token scopes and revocation')
