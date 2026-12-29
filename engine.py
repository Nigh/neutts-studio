import json
import os
import re
import warnings
from collections.abc import Iterator
from contextlib import closing
from importlib.resources import files
from io import BytesIO
from pathlib import Path

import numpy as np
import soundfile as sf
from neutts import NeuTTSMini


_LANGUAGES = {"zh", "en", "fr", "de", "es", "pt", "it", "ko", "ja"}


def check_text(text: str | None, language: str) -> None:
    if language not in _LANGUAGES:
        raise ValueError("不支持该语言。")
    if not text or not text.strip() or "\x00" in text:
        raise ValueError("请填写有效的文本或逐字稿。")


def _chinese_parts(text: str) -> tuple[str, ...]:
    # Mini 1 can lose syllable alignment after embedded English. Preserve names
    # and abbreviations, but give the final Chinese clause its own timing.
    if not re.search('[a-z]', text):
        return (text,)

    def separate(match: re.Match) -> str:
        phrase = match[0]
        if phrase.isupper() or len(phrase) == 1:
            return phrase
        left = match.string[:match.start()].rstrip()
        right = match.string[match.end():].lstrip()
        if left and '\u3400' <= left[-1] <= '\u9fff':
            phrase = '，' + phrase
        if right and '\u3400' <= right[0] <= '\u9fff':
            phrase += '，'
        return phrase

    # Find the break before adding pauses, so we never split on an artificial one.
    boundary = re.search(r'[，,。！？!?；;\n]\s*(?=[\u3400-\u9fff][^A-Za-z]*$)', text)
    parts = (text[:boundary.end()], text[boundary.end():]) if boundary else (text,)
    return tuple(re.sub(r'[A-Za-z]+(?:[ \t]+[A-Za-z]+)*', separate, part) for part in parts)


def _recording(wav: bytes) -> tuple[np.ndarray, int]:
    try:
        with sf.SoundFile(BytesIO(wav)) as audio:
            rate = audio.samplerate
            if audio.format not in ("WAV", "WAVEX") or audio.channels != 1 or not 16000 <= rate <= 44100:
                raise ValueError("请上传采样率为 16–44.1 kHz 的单声道 WAV 录音。")
            if not 2 * rate <= audio.frames <= 20 * rate:
                raise ValueError("录音须为 2–20 秒，建议 5–8 秒。")
            samples = audio.read(audio.frames, dtype="float32")
            if len(samples) != audio.frames or not np.isfinite(samples).all() or not samples.any():
                raise ValueError("录音不完整、损坏或无声，请重新录制。")
            return samples, rate
    except sf.SoundFileError:
        raise ValueError("无法读取录音，请上传有效的 WAV 文件。") from None


class Engine:
    def __init__(self, models: Path):
        self._models = models.resolve()
        # 绑定会把不存在的目录视为远程仓库，必须先检查本地文件。
        required = (NeuTTSMini.BACKBONE_FILE, NeuTTSMini.DECODER_FILE, NeuTTSMini.ENCODER_FILE,
                    "config.json", "japanese/sys.dic")
        if not all((self._models / name).is_file() for name in required):
            raise ValueError("本地模型文件不完整，请检查模型目录。")
        self._tts = NeuTTSMini(backbone_repo=str(self._models), neural_engine="off", telemetry=False,
                                n_threads=int(os.environ.get("NEUTTS_THREADS", "3")))
        catalog = files("neutts").joinpath("voices", "voices.json")
        self.voices = [
            {"id": key, "name": key.capitalize(), "language": info["language"], "builtin": True}
            for key, info in json.loads(catalog.read_text(encoding="utf-8")).items()
            if info["language"] in _LANGUAGES
        ]

    def clone(self, voice_id: str, wav: bytes, transcript: str, language: str, path: Path) -> None:
        check_text(transcript, language)
        recording = _recording(wav)
        try:
            self._tts.add_voice(voice_id, recording, transcript, language, save_as=path)
            self._tts.remove_voice(voice_id)
        except (ValueError, RuntimeError, OSError):
            raise ValueError("无法创建音色，请使用清晰的单人录音，并核对逐字稿和语言。") from None

    def synthesize(
        self, voice_id: str, text: str, language: str, path: Path | None,
        transcript: str | None, voice_language: str,
    ) -> Iterator[bytes]:
        check_text(text, language)
        if path is None:
            if not any(voice["id"] == voice_id for voice in self.voices):
                raise ValueError("未找到该内置音色。")
        else:
            check_text(transcript, voice_language)
            try:
                self._tts.add_voice(voice_id, path, transcript, voice_language)
            except (ValueError, RuntimeError, OSError):
                raise ValueError("无法加载自定义音色，请重新创建。") from None
        try:
            with warnings.catch_warnings():
                warnings.filterwarnings("error", message="the audio stopped at the 30 s limit", category=UserWarning)
                remaining = 30 * 24000
                parts = _chinese_parts(text) if language == 'zh' else (text,)
                for part in parts:
                    before = remaining
                    with closing(self._tts.infer_stream(part, speaker=voice_id, language=language)) as stream:
                        for samples in stream:
                            if not samples.size:
                                continue
                            remaining -= samples.size
                            if remaining < 0:
                                raise UserWarning("the audio stopped at the 30 s limit")
                            yield np.clip(samples * 32768, -32768, 32767).astype('<i2').tobytes()
                    if remaining == before:
                        raise ValueError
        except UserWarning:
            raise ValueError("语音超过单次 30 秒上限，请分段合成。") from None
        except (ValueError, RuntimeError, OSError):
            raise ValueError("无法合成，请检查文本和语言，或将文本分成每段不超过 30 秒的短句。") from None
        finally:
            if path is not None:
                self._tts.remove_voice(voice_id)
