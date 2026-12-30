'use strict';

const $ = id => document.getElementById(id);
const languages = {
  zh: ['中文', '早上好，阳光穿过树叶，落在窗边的书桌上。'],
  en: ['英语', 'Good morning. Sunlight filters through the leaves onto the desk by the window.'],
  fr: ['法语', 'Bonjour. Le soleil traverse les feuilles et éclaire le bureau près de la fenêtre.'],
  de: ['德语', 'Guten Morgen. Das Sonnenlicht fällt durch die Blätter auf den Tisch am Fenster.'],
  es: ['西班牙语', 'Buenos días. La luz del sol atraviesa las hojas e ilumina el escritorio junto a la ventana.'],
  pt: ['葡萄牙语', 'Bom dia. A luz do sol passa pelas folhas e ilumina a mesa junto à janela.'],
  it: ['意大利语', 'Buongiorno. Il sole filtra tra le foglie e illumina la scrivania vicino alla finestra.'],
  ko: ['韩语', '좋은 아침입니다. 나뭇잎 사이로 햇살이 비쳐 창가의 책상 위에 내려앉습니다.'],
  ja: ['日语', 'おはようございます。木の葉の間から日差しが差し込み、窓辺の机を照らしています。'],
};
for (const [code, [name]] of Object.entries(languages)) {
  $('language').add(new Option(name, code));
  $('sourceLanguage').add(new Option(name, code));
}

// 登录页的静态声波纹理。只绘制一次，不采集音频。
const pen = $('ribbon').getContext('2d');
const ink = pen.createLinearGradient(0, 0, 960, 0);
ink.addColorStop(0, '#0b877a');
ink.addColorStop(.56, '#116960');
ink.addColorStop(1, '#4687cf');
pen.strokeStyle = ink;
pen.globalAlpha = .52;
pen.lineWidth = 1.7;
for (let i = 0; i < 66; i++) {
  pen.beginPath();
  for (let x = 0; x <= 960; x += 3) {
    const t = x / 960;
    const amplitude = 35 + 165 * Math.sin(t * Math.PI) ** 2;
    pen.lineTo(x, 323 + (i - 33) * 2.4 + amplitude * Math.sin(10 * t + .056 * i) * Math.cos(t * 4 - .013 * i));
  }
  pen.stroke();
}

let voices = [];
let synthesizing = false;

const session = new AbortController();

async function requestApi(path, method = 'GET', data, options = {}) {
  const headers = { Authorization: 'Session', ...options.headers };
  if (data && !(data instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
    data = JSON.stringify(data);
  }
  let response;
  try {
    response = await fetch(`/api/${path}`, {
      method, headers, body: data, cache: 'no-store', redirect: 'error', signal: options.signal || session.signal,
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new Error('无法连接服务，请检查网络和服务状态。');
  }
  if (!response.ok) {
    if (response.status === 401 && !$('studio').hidden) location.reload();
    const detail = await response.json().catch(() => null);
    const error = new Error(detail?.error || `请求失败（${response.status}）`);
    error.status = response.status;
    throw error;
  }
  return response;
}

async function api(path, method, data) {
  const response = await requestApi(path, method, data);
  if (response.status === 204) return;
  return path === 'tts' ? response.blob() : response.json();
}

function submit(form, task, error = form.querySelector('.error')) {
  form.onsubmit = async event => {
    event.preventDefault();
    if (form.inert) return;
    form.inert = true;
    form.setAttribute('aria-busy', 'true');
    error.textContent = '';
    try {
      await task();
    } catch (e) {
      error.textContent = e.message;
    } finally {
      form.inert = false;
      form.removeAttribute('aria-busy');
    }
  };
}

function login(token) {
  return requestApi('session', 'POST', null, { headers: { Authorization: `Bearer ${token}` } });
}

async function openStudio() {
  renderTokens(await api('tokens'));
  voices = await api('voices');
  renderVoices('mei');
  $('admin').value = '';
  $('gate').hidden = true;
  $('studio').hidden = false;
  $('text').focus();
  refreshHistory();
  clock = setInterval(tick, 1000);
}

submit($('login'), async () => {
  await login($('admin').value.trim());
  await openStudio();
});
$('logout').onclick = async () => {
  try {
    await api('session', 'DELETE');
    dispose();
    location.reload();
  } catch (error) {
    alert(`退出失败：${error.message}`);
  }
};

const loginSettings = $('loginSettings');
$('changeLogin').onclick = () => {
  $('loginStatus').textContent = '';
  loginSettings.showModal();
};
$('randomLogin').onclick = () => {
  const input = $('newLogin');
  input.value = 'admin_' + Array.from(crypto.getRandomValues(new Uint8Array(32)), n => n.toString(16).padStart(2, '0')).join('');
  $('confirmLogin').value = '';
  $('copyStatus').textContent = '已生成，请复制并妥善保存。';
};
$('newLogin').oninput = () => { $('copyStatus').textContent = ''; };
$('copyLogin').onclick = async () => {
  const input = $('newLogin');
  if (!input.value) return input.focus();
  try {
    await navigator.clipboard.writeText(input.value);
    $('copyStatus').textContent = '已复制新 Token。';
  } catch {
    input.type = 'text';
    input.focus();
    input.select();
    $('copyStatus').textContent = '请手动复制选中的新 Token。';
  }
};
$('newLogin').onblur = () => { $('newLogin').type = 'password'; };
loginSettings.onclose = () => {
  $('loginForm').reset();
  $('copyStatus').textContent = '';
  loginSettings.querySelector('.error').textContent = '';
};
submit($('loginForm'), async () => {
  const next = $('newLogin').value;
  if (next !== $('confirmLogin').value) throw new Error('两次输入的新 Token 不一致。');
  await api('admin/token', 'PUT', { current: $('currentLogin').value, new: next });
  loginSettings.close();
  try {
    await login(next);
    $('loginStatus').textContent = '登录 Token 已修改，其他浏览器需重新登录。';
  } catch {
    location.reload();
  }
});

for (const button of document.querySelectorAll('[data-copy]')) {
  button.onclick = async () => {
    const target = $(button.dataset.copy);
    const status = target.closest('.instructions, .snippet, dialog').querySelector('[role=status]');
    try {
      await navigator.clipboard.writeText(target.textContent);
      status.textContent = '已复制';
    } catch {
      const range = document.createRange();
      range.selectNodeContents(target);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      status.textContent = '浏览器不允许自动复制，请手动复制选中的内容。';
    }
  };
}

function showPage(page) {
  for (const tab of document.querySelectorAll('[data-page]')) {
    const current = page === tab.dataset.page;
    $(tab.dataset.page).hidden = !current;
    if (current) tab.setAttribute('aria-current', 'page');
    else tab.removeAttribute('aria-current');
  }
  stopPlayback();
  if (page === 'speech') refreshHistory();
  if (page === 'tokensPage') {
    const voice = selectedVoice();
    const body = { voice: voice.id, language: voice.language, text: languages[voice.language][1] };
    $('curl').textContent = `curl -fsS '${location.origin}/api/voices' -H "Authorization: Bearer $NEUTTS_TOKEN"

curl -fsS '${location.origin}/api/tts' \\
  -H "Authorization: Bearer $NEUTTS_TOKEN" \\
  -H 'Content-Type: application/json' \\
  -d '${JSON.stringify(body)}' -o speech.wav`;
    document.querySelector('.snippet [role=status]').textContent = '';
  }
  window.scrollTo(0, 0);
}
for (const tab of document.querySelectorAll('[data-page]')) tab.onclick = () => showPage(tab.dataset.page);
for (const cancel of document.querySelectorAll('.cancel')) cancel.onclick = () => cancel.closest('dialog').close();
for (const dialog of document.querySelectorAll('dialog')) {
  dialog.oncancel = event => {
    if (dialog.querySelector('[inert]')) event.preventDefault();
  };
}

function setAudio(player, blob) {
  player.pause();
  if (player.hasAttribute('src')) URL.revokeObjectURL(player.src);
  player.hidden = !blob;
  if (blob) player.src = URL.createObjectURL(blob);
  else {
    player.removeAttribute('src');
    player.load();
  }
}
function selectedVoice() {
  return voices.find(voice => voice.id === $('voice').value);
}
$('text').oninput = () => { $('counter').textContent = `${$('text').value.length} / 300`; };
$('example').onclick = () => {
  const text = $('text');
  if (text.value && !confirm('用示例替换当前文本？')) return;
  text.value = languages[$('language').value][1];
  text.oninput();
  text.focus();
};

function updateSynthesisButtons() {
  $('generate').disabled = synthesizing;
  for (const button of document.querySelectorAll('.listen')) button.disabled = synthesizing;
}
async function withSynthesis(task) {
  if (synthesizing) return;
  synthesizing = true;
  updateSynthesisButtons();
  try {
    return await task();
  } finally {
    synthesizing = false;
    updateSynthesisButtons();
  }
}

const rows = new Map();
let historyRequest = 0;
let serverOffset = 0;
let clock;

function countdown(seconds) {
  const parts = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60];
  return parts.map(part => String(part).padStart(2, '0')).join(':');
}

function updateRow(row, position) {
  const playing = row.id === activeId && !player.paused;
  const action = playing ? '暂停' : '播放';
  row.toggle.textContent = action;
  row.toggle.setAttribute('aria-label', `${action}第 ${row.id} 条语音`);
  row.range.value = position;
  row.elapsed.textContent = `${position.toFixed(2)} / ${row.duration.toFixed(2)} 秒`;
  row.range.setAttribute('aria-valuetext', row.elapsed.textContent);
}

function createRow(item) {
  const { id, duration } = item;
  const node = $('historyRow').content.firstElementChild.cloneNode(true);
  const row = {
    id, duration, node, toggle: node.querySelector('.toggle'), range: node.querySelector('input'),
    elapsed: node.querySelector('.elapsed'), expiry: node.querySelector('.expiry'),
  };
  node.querySelector('p').textContent = item.text;
  row.range.max = duration;
  row.range.setAttribute('aria-label', `第 ${id} 条语音播放进度`);
  row.range.oninput = () => {
    const position = row.range.valueAsNumber;
    if (id === activeId) player.currentTime = position;
    updateRow(row, position);
  };
  row.toggle.onclick = () => togglePlayback(row);
  const download = node.querySelector('.download');
  download.setAttribute('aria-label', `下载 WAV，第 ${id} 条语音`);
  download.onclick = () => downloadWav(item);
  updateRow(row, id === activeId ? player.currentTime : 0);
  rows.set(id, row);
  return row;
}

function removeRow(id) {
  if (id === activeId || id === streamId || id === pendingId) stopPlayback();
  rows.get(id)?.node.remove();
  rows.delete(id);
  $('empty').hidden = rows.size !== 0;
}

function tick() {
  const now = performance.now() + serverOffset;
  let expired = false;
  for (const row of rows.values()) {
    const seconds = Math.ceil((row.expires - now) / 1000);
    if (seconds <= 0) {
      removeRow(row.id);
      expired = true;
    } else {
      row.expiry.textContent = `${countdown(seconds)} 后过期`;
    }
  }
  if (expired) refreshHistory();
}

async function refreshHistory() {
  const request = ++historyRequest;
  try {
    const { now, items } = await api('history');
    if (request !== historyRequest) return;
    serverOffset = now / 1000 - performance.now();
    const current = new Set(items.map(item => item.id));
    for (const id of rows.keys()) if (!current.has(id)) removeRow(id);
    const list = $('history');
    items.forEach((item, index) => {
      const row = rows.get(item.id) || createRow(item);
      row.expires = item.expires_at / 1000;
      const name = voices.find(v => v.id === item.voice)?.name || item.voice;
      row.node.querySelector('h3').textContent = `${name} · ${languages[item.language][0]}`;
      const before = list.children[index] || null;
      if (before !== row.node) {
        if (list.moveBefore && row.node.isConnected) list.moveBefore(row.node, before);
        else list.insertBefore(row.node, before);
      }
    });
    $('empty').hidden = items.length !== 0;
    $('historyError').textContent = '';
    tick();
  } catch (error) {
    if (request === historyRequest) $('historyError').textContent = `无法加载最近合成：${error.message}`;
  }
}
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && !$('studio').hidden) refreshHistory();
});

const player = new Audio();
const sources = new Set();
let context;
let playback = 0;
let activeId, pendingId, streamId, replayRequest;

function syncPlayer() {
  const row = rows.get(activeId);
  if (row) updateRow(row, player.currentTime);
  $('stop').hidden = player.paused && !sources.size;
}
player.ontimeupdate = player.onplay = player.onpause = player.onended = syncPlayer;

function stopPlayback() {
  playback++;
  replayRequest?.abort();
  pendingId = streamId = null;
  for (const source of sources) source.stop();
  sources.clear();
  const previous = rows.get(activeId);
  activeId = null;
  setAudio(player, null);
  if (previous) updateRow(previous, 0);
  $('preview').pause();
  $('stop').hidden = true;
  return playback;
}
$('stop').onclick = stopPlayback;

async function startPlayer(sequence) {
  try {
    await player.play();
  } catch (error) {
    if (sequence === playback && error.name !== 'AbortError') {
      $('playError').textContent = '无法自动播放，请点击记录中的播放按钮。';
    }
  }
}

function playBlob(id, blob, sequence, position = 0) {
  if (sequence !== playback) return;
  activeId = id;
  setAudio(player, blob);
  player.currentTime = position;
  return startPlayer(sequence);
}

async function fetchWav(id, renew, signal) {
  try {
    const path = `history/${id}/${renew ? 'play' : 'wav'}`;
    const response = await requestApi(path, renew ? 'POST' : 'GET', null, { signal });
    return await response.blob();
  } catch (error) {
    if (error.status === 404) {
      removeRow(id);
      refreshHistory();
    }
    if (error.name !== 'AbortError') $('playError').textContent = error.message;
  }
}

async function replay(id, sequence, renew) {
  replayRequest = new AbortController();
  pendingId = id;
  const blob = await fetchWav(id, renew, replayRequest.signal);
  if (sequence !== playback) return;
  pendingId = null;
  if (!blob) return;
  if (renew) refreshHistory();
  const row = rows.get(id);
  const position = row && row.range.valueAsNumber < row.duration ? row.range.valueAsNumber : 0;
  return playBlob(id, blob, sequence, position);
}

function togglePlayback(row) {
  $('playError').textContent = '';
  if (activeId === row.id && !player.ended) {
    if (player.paused) startPlayer(playback);
    else player.pause();
  } else {
    replay(row.id, stopPlayback(), true);
  }
}

async function downloadWav(item) {
  $('playError').textContent = '';
  const blob = await fetchWav(item.id, false);
  if (!blob) return;
  const link = document.createElement('a');
  link.download = `neutts-${item.voice}.wav`;
  link.href = URL.createObjectURL(blob);
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

async function enableStreaming() {
  if (!window.AudioContext || !window.ReadableStream || !('body' in Response.prototype)) return false;
  try {
    context ??= new AudioContext();
    if (context.state === 'suspended') await context.resume();
    return context.state === 'running';
  } catch {
    return false;
  }
}

function schedule(encoded, nextTime) {
  const bytes = Uint8Array.fromBase64 ? Uint8Array.fromBase64(encoded)
    : Uint8Array.from(atob(encoded), char => char.charCodeAt(0));
  const view = new DataView(bytes.buffer);
  const buffer = context.createBuffer(1, bytes.length / 2, 24000);
  const samples = buffer.getChannelData(0);
  for (let i = 0; i < samples.length; i++) samples[i] = view.getInt16(2 * i, true) / 32768;
  const source = context.createBufferSource();
  source.buffer = buffer;
  source.connect(context.destination);
  source.onended = () => {
    sources.delete(source);
    if (!sources.size && player.paused) $('stop').hidden = true;
  };
  const when = Math.max(nextTime, context.currentTime + 0.02);
  source.start(when);
  sources.add(source);
  $('stop').hidden = false;
  return when + buffer.duration;
}

async function readStream(response, sequence) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let pending = '';
  let nextTime = 0;
  let id;
  try {
    while (true) {
      const { done, value } = await reader.read();
      pending += decoder.decode(value, { stream: !done });
      const lines = pending.split('\n');
      pending = lines.pop();
      for (const line of lines) {
        const event = JSON.parse(line);
        if (event.error) throw new Error(event.error);
        if (event.pcm && sequence === playback) nextTime = schedule(event.pcm, nextTime);
        if (event.done) id = event.done;
      }
      if (done) break;
    }
    if (!id || pending) throw new Error('合成流中断，请重试。');
  } catch (error) {
    if (sequence === playback) stopPlayback();
    reader.cancel().catch(() => {});
    throw error;
  } finally {
    reader.releaseLock();
  }
  if (sequence !== playback) return;
  if (nextTime) streamId = id;
  else await replay(id, sequence, false);
}

submit($('synthesize'), () => withSynthesis(async () => {
  const text = $('text').value.trim();
  if (!text) throw new Error('请输入要朗读的文本。');
  const data = { voice: $('voice').value, text, language: $('language').value };
  const sequence = stopPlayback();
  const label = $('generate').querySelector('span');
  $('playError').textContent = '';
  $('speechStatus').textContent = label.textContent = '正在合成…';
  try {
    const headers = await enableStreaming() ? { Accept: 'application/x-ndjson' } : {};
    const response = await requestApi('speech', 'POST', data, { headers });
    if (response.headers.get('Content-Type').startsWith('audio/wav')) {
      await playBlob(Number(response.headers.get('X-Speech-Id')), await response.blob(), sequence);
    } else {
      await readStream(response, sequence);
    }
    $('speechStatus').textContent = '合成完成';
    refreshHistory();
  } catch (error) {
    $('speechStatus').textContent = '';
    throw error;
  } finally {
    label.textContent = '合成语音';
  }
}));

async function listen(voice) {
  const sequence = stopPlayback();
  const player = $('preview');
  const message = $('audition').querySelector('.error');
  $('audition').hidden = false;
  setAudio(player, null);
  message.textContent = '';
  $('previewName').textContent = `${voice.name} · 正在生成试听…`;
  try {
    const wav = await withSynthesis(() => api('tts', 'POST', {
      voice: voice.id, text: languages[voice.language][1], language: voice.language,
    }));
    $('previewName').textContent = voice.name;
    if (session.signal.aborted) return;
    setAudio(player, wav);
    if (sequence === playback && !$('libraryPage').hidden) {
      try {
        await player.play();
      } catch (error) {
        if (error.name !== 'AbortError') message.textContent = '请点击播放器试听。';
      }
    }
  } catch (error) {
    $('previewName').textContent = voice.name;
    message.textContent = error.message;
  }
}

function renderVoices(selected = $('voice').value) {
  const selector = $('voice');
  selector.replaceChildren();
  $('mine').replaceChildren();
  $('builtins').replaceChildren();
  for (const voice of voices) {
    const language = languages[voice.language][0];
    selector.add(new Option(`${voice.name} · ${language}${voice.builtin ? '' : ' · 自建'}`, voice.id));
    const card = $('voiceCard').content.firstElementChild.cloneNode(true);
    card.querySelector('h3').textContent = voice.name;
    card.querySelector('small').textContent = `${language} · ${voice.id}`;
    card.querySelector('.listen').onclick = () => listen(voice);
    card.querySelector('.choose').onclick = () => {
      selector.value = voice.id;
      showPage('speech');
      $('text').focus();
    };
    if (voice.builtin) {
      card.querySelector('.rename').remove();
      card.querySelector('.delete').remove();
    } else {
      card.querySelector('.rename').onclick = () => change('rename', voice);
      card.querySelector('.delete').onclick = () => change('delete', voice);
    }
    $(voice.builtin ? 'builtins' : 'mine').append(card);
  }
  if (!$('mine').childElementCount) $('mine').textContent = '还没有自建音色，可上传音频或录制一段声音。';
  if (voices.some(v => v.id === selected)) selector.value = selected;
  updateSynthesisButtons();
}

function change(operation, item) {
  const rename = operation === 'rename';
  const token = operation === 'revoke';
  const verb = rename ? '改名' : token ? '撤销' : '删除';
  const form = $('actionForm');
  form.querySelector('.error').textContent = '';
  $('actionTitle').textContent = rename ? '音色改名' : token ? '撤销 API Token' : '删除音色';
  $('actionDetail').textContent = rename ? '' : `确认${verb}「${item.name}」？${token ? '使用它的应用将立即失去访问权限。' : '此操作无法撤销。'}`;
  $('renameLabel').hidden = !rename;
  $('newName').disabled = !rename;
  $('newName').value = item.name;
  $('confirm').className = rename ? 'primary' : 'destructive';
  $('confirm').textContent = rename ? '保存' : verb;
  submit(form, async () => {
    const path = `${token ? 'tokens' : 'voices'}/${encodeURIComponent(item.id)}`;
    if (rename) {
      const name = $('newName').value.trim();
      if (!name) throw new Error('请输入音色名称。');
      await api(path, 'PATCH', { name });
      item.name = name;
    } else {
      await api(path, 'DELETE');
      if (token) renderTokens(await api('tokens'));
      else voices = voices.filter(voice => voice.id !== item.id);
    }
    if (!token) {
      renderVoices();
      refreshHistory();
    }
    $('action').close();
  });
  $('action').showModal();
  if (rename) $('newName').select();
}

function renderTokens(tokens) {
  $('tokens').replaceChildren();
  if (!tokens.length) $('tokens').textContent = '暂无 API Token';
  for (const token of tokens) {
    const row = document.createElement('div');
    row.className = 'row token';
    const name = document.createElement('strong');
    name.textContent = token.name;
    const prefix = document.createElement('code');
    prefix.textContent = `${token.prefix}…`;
    const date = document.createElement('small');
    date.textContent = new Date(typeof token.created_at === 'number' ? token.created_at * 1000 : token.created_at).toLocaleString('zh-CN');
    const revoke = document.createElement('button');
    revoke.className = 'quiet danger';
    revoke.textContent = '撤销';
    revoke.onclick = () => change('revoke', token);
    row.append(name, prefix, date, revoke);
    $('tokens').append(row);
  }
}
submit($('addToken'), async () => {
  const name = $('tokenName').value.trim();
  if (!name) throw new Error('请输入 Token 名称。');
  const created = await api('tokens', 'POST', { name });
  $('tokenName').value = '';
  $('plain').textContent = created.token;
  $('secret').showModal();
  renderTokens(await api('tokens'));
}, $('tokenError'));
$('secret').onclose = () => {
  $('plain').textContent = '';
  $('secret').querySelector('[role=status]').textContent = '';
};

// OfflineAudioContext 在解码时重采样；多声道通过浏览器的扬声器混音规则转为单声道。
async function convertAudio(file) {
  const rate = 24000;
  const decoder = new OfflineAudioContext(1, 1, rate);
  let audio;
  try {
    audio = await decoder.decodeAudioData(await file.arrayBuffer());
  } catch {
    throw new Error('浏览器无法解码此音频，请更换音频文件。');
  }
  if (audio.duration < 2 || audio.duration > 20) {
    throw new Error(`音频时长为 ${audio.duration.toFixed(2)} 秒，请选用 2–20 秒的录音。`);
  }
  if (audio.numberOfChannels > 1) {
    const mixer = new OfflineAudioContext(1, audio.length, rate);
    const source = mixer.createBufferSource();
    source.buffer = audio;
    source.connect(mixer.destination);
    source.start();
    audio = await mixer.startRendering();
  }
  const samples = audio.getChannelData(0);
  const wav = new DataView(new ArrayBuffer(44 + samples.length * 2));
  wav.setUint32(0, 0x52494646); // RIFF
  wav.setUint32(4, wav.byteLength - 8, true);
  wav.setUint32(8, 0x57415645); // WAVE
  wav.setUint32(12, 0x666d7420); // fmt
  wav.setUint32(16, 16, true);
  wav.setUint16(20, 1, true);
  wav.setUint16(22, 1, true);
  wav.setUint32(24, rate, true);
  wav.setUint32(28, rate * 2, true);
  wav.setUint16(32, 2, true);
  wav.setUint16(34, 16, true);
  wav.setUint32(36, 0x64617461); // data
  wav.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    wav.setInt16(44 + 2 * i, Math.max(-32768, Math.min(32767, Math.round(samples[i] * 32768))), true);
  }
  return new Blob([wav], { type: 'audio/wav' });
}

const voiceError = $('voiceForm').querySelector('.error');
const canRecord = window.isSecureContext && navigator.mediaDevices?.getUserMedia && window.MediaRecorder;
if (!canRecord) {
  $('micNote').textContent = window.isSecureContext ? '浏览器不支持录音，请上传音频。' : '录音需要 HTTPS 或 localhost，当前可上传音频。';
}
let recording;
let reference;
let operationId = 0;
function audioControls(busy, status = '') {
  $('record').disabled = !canRecord || (busy && !recording);
  $('record').querySelector('span').textContent = recording ? '停止录音' : '开始录音';
  $('record').classList.toggle('destructive', Boolean(recording));
  $('uploadFile').disabled = busy;
  $('saveVoice').disabled = busy;
  $('audioStatus').textContent = status;
}
function clearSource() {
  operationId++;
  if (recording) {
    recording.onstop = null;
    recording.onerror = null;
    recording.stream.getTracks().forEach(track => track.stop());
    recording = null;
  }
  reference = null;
  setAudio($('reference'), null);
  $('file').value = '';
  voiceError.textContent = '';
  audioControls(false);
}
async function prepare(file) {
  clearSource();
  const id = operationId;
  audioControls(true, '正在处理音频…');
  try {
    const wav = await convertAudio(file);
    if (id !== operationId) return;
    reference = wav;
    setAudio($('reference'), wav);
    audioControls(false, `${((wav.size - 44) / 48000).toFixed(1)} 秒 · 24 kHz · 单声道 WAV`);
  } catch (error) {
    if (id !== operationId) return;
    audioControls(false);
    voiceError.textContent = error.message;
  }
}
$('uploadFile').onclick = () => $('file').click();
$('file').onchange = () => {
  if ($('file').files.length) prepare($('file').files[0]);
};
$('record').onclick = async () => {
  if (recording) {
    if (recording.state === 'recording') recording.stop();
    return;
  }
  clearSource();
  const id = operationId;
  audioControls(true, '请允许使用麦克风…');
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (id !== operationId) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    const recorder = new MediaRecorder(stream);
    recording = recorder;
    const chunks = [];
    recorder.ondataavailable = event => chunks.push(event.data);
    recorder.onerror = () => {
      clearSource();
      voiceError.textContent = '录音失败，请重试或上传文件。';
    };
    recorder.onstop = () => prepare(new Blob(chunks, { type: recorder.mimeType }));
    recorder.start();
    const start = performance.now();
    audioControls(true, '录音中 · 0 秒');
    const timer = setInterval(() => {
      if (recording !== recorder || recorder.state !== 'recording') {
        clearInterval(timer);
        return;
      }
      const seconds = Math.floor((performance.now() - start) / 1000);
      $('audioStatus').textContent = `录音中 · ${seconds} 秒`;
      if (seconds >= 19) recorder.stop();
    }, 250);
  } catch {
    stream?.getTracks().forEach(track => track.stop());
    if (id !== operationId) return;
    clearSource();
    voiceError.textContent = '无法录音，请检查麦克风和浏览器权限，或上传音频。';
  }
};
for (const button of document.querySelectorAll('.create')) {
  button.onclick = () => {
    stopPlayback();
    audioControls(false);
    $('newVoice').showModal();
  };
}
$('newVoice').onclose = () => {
  clearSource();
  $('voiceForm').reset();
};
function dispose() {
  if (session.signal.aborted) return;
  historyRequest++;
  clearInterval(clock);
  session.abort();
  stopPlayback();
  context?.close();
  setAudio($('preview'), null);
  clearSource();
}
window.addEventListener('pagehide', dispose);
window.addEventListener('pageshow', event => {
  if (event.persisted) location.reload();
});
submit($('voiceForm'), async () => {
  const data = new FormData($('voiceForm'));
  if (!data.get('name').trim()) throw new Error('请输入音色名称。');
  if (!reference) throw new Error('请先录音或上传参考音频。');
  if (!data.get('transcript').trim()) throw new Error('请填写逐字稿。');
  data.set('audio', reference, 'reference.wav');
  const voice = await api('voices', 'POST', data);
  voices.unshift(voice);
  renderVoices(voice.id);
  $('newVoice').close();
});

openStudio().catch(error => {
  $('gate').hidden = false;
  if (error.status !== 401) $('login').querySelector('.error').textContent = error.message;
  $('admin').focus();
});
