"""Fetch missing model files at build time; verify cached files too."""
import hashlib
import shutil
from pathlib import Path
from urllib.request import urlopen

BASE = 'https://huggingface.co/lunahr/neutts-mini-1-ungated/resolve/43e256bfa43f1f6d8e00427f716670acbc729819/'
FILES = {
    'neutts-backbone-q8_0.gguf': '03385d49ed39ff33cb560cb996b4d687c2bd504d9f9cc4bc1e829ee6deb7c119',
    'neutts-decoder-q8_0.gguf': '3d08dd4dc9ba827b15aa14dc6e3f84bf5fee78d72f4e70ceb204090025bdc72d',
    'neutts-voice-encoder-q8_0.gguf': '716fae94ff76eabd4dca162e6b07f37f4c8b020478bf67ee84dc0b7f9a7a4f08',
    'config.json': 'ec547e9ac8d964987062919bbc89c9d5145ca7190f8dd7f517041ec6805ee574',
    'LICENSE': 'bd94b97b12bd2f5f70a2d54b51e74a4a9cc057f18684f51492b51f2a8fef2fe9',
    'THIRD_PARTY_NOTICES.md': '2de9fcd01bab616fcd49dd545659d0e69a95f0823d5e7b6d6376a074983fc32c',
    'licenses/Apache-2.0.txt': 'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30',
    'japanese/COPYING': 'f4eca42ebd930e2c6e57fca58319d989bebcd1510cb7714b149c50f5425135ea',
    'japanese/char.bin': '888ee94c5a8a7a26d24ab3f1b7155441351954fd51ea06b4a2f78bd742492b2f',
    'japanese/left-id.def': 'db1adac8a7f9e5854cd82ea044c85115249206c8181b9d88cf92ae2ee5e87b84',
    'japanese/matrix.bin': '62fd16b4f64c851d5dc352ef0d5740c5fc83ddc7c203b2b0b1fc5271969a14ce',
    'japanese/pos-id.def': '3460aa742053085af47cdfc889a1e0e6f557e89b406e501ba81c9ccc286de0c7',
    'japanese/rewrite.def': '7f7c8dfbfe24092e8a149a9b6e0a3a7f1c2cf37d6c3dc29d1cccc6c004da9c1c',
    'japanese/right-id.def': 'db1adac8a7f9e5854cd82ea044c85115249206c8181b9d88cf92ae2ee5e87b84',
    'japanese/sys.dic': 'ca57d9029691a70a5dfb99afc2844180256161d7130da65b1a867510e129b9a6',
    'japanese/unk.dic': 'ce97851ecda075914fa3ffe7294a1ab34ee4f6d56ba6bf9197d74143b5dffbfe',
}

for name, expected in FILES.items():
    path = Path(__file__).parent / name
    source = path if path.exists() else path.with_suffix('.part')
    if source != path:
        path.parent.mkdir(exist_ok=True)
        with urlopen(BASE + name, timeout=120) as response, source.open('wb') as out:
            shutil.copyfileobj(response, out)
    with source.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != expected:
            raise SystemExit(f'SHA256 mismatch: {source}')
    if source != path:
        source.replace(path)
    print('Verified', name)
