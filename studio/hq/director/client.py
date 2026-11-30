"""무료 제미나이 편대 클라이언트 ($0).

- 키: /workspace/work/gemini_keys.json (존 님 계정 8개) — 없으면 환경변수 GEMINI_KEYS(콤마)
- 모델 폴백: 3.6-flash → 3.5-flash → 3.1-flash-lite → flash-lite-latest
- 429/503이면 다음 키로 넘어간다. 유료 결제 없음(무료 티어 키만).
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

KEYS_FILE = Path(os.environ.get('GEMINI_KEYS_FILE', '/workspace/work/gemini_keys.json'))
MODELS = os.environ.get(
    'DIRECTOR_MODELS',
    'gemini-3.6-flash,gemini-3.5-flash,gemini-3.1-flash-lite,gemini-flash-lite-latest',
).split(',')
API = 'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent'


def keys() -> list[str]:
    if KEYS_FILE.exists():
        d = json.loads(KEYS_FILE.read_text())
        vals = list(d.values()) if isinstance(d, dict) else list(d)
        return [v for v in vals if isinstance(v, str) and len(v) > 20]
    env = os.environ.get('GEMINI_KEYS', '')
    return [k.strip() for k in env.split(',') if k.strip()]


def call(prompt: str, *, image_paths: list[Path] | None = None, json_out: bool = True,
         temperature: float = 0.35, max_tokens: int = 8192, timeout: int = 120) -> dict:
    """텍스트(+이미지) → JSON. 실패하면 예외. 호출 로그는 out/director/calls.jsonl 에 남는다."""
    ks = keys()
    if not ks:
        raise RuntimeError('GEMINI 키 없음')
    parts: list[dict] = [{'text': prompt}]
    for p in image_paths or []:
        import base64
        parts.append({'inline_data': {'mime_type': 'image/jpeg',
                                      'data': base64.b64encode(Path(p).read_bytes()).decode()}})
    body = {'contents': [{'role': 'user', 'parts': parts}],
            'generationConfig': {'temperature': temperature, 'maxOutputTokens': max_tokens,
                                 'thinkingConfig': {'thinkingBudget': 0},
                                 **({'responseMimeType': 'application/json'} if json_out else {})}}
    last: Exception | None = None
    for model in MODELS:
        for i, k in enumerate(ks):
            req = urllib.request.Request(
                API.format(model=model), data=json.dumps(body).encode(),
                headers={'Content-Type': 'application/json', 'x-goog-api-key': k}, method='POST')
            t0 = time.time()
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    data = json.loads(r.read())
                txt = data['candidates'][0]['content']['parts'][0]['text']
                _log(model, i, time.time() - t0, 'ok', len(txt))
                if not json_out:
                    return {'text': txt}
                return _parse_json(txt)
            except urllib.error.HTTPError as e:
                code = e.code
                _log(model, i, time.time() - t0, f'http{code}', 0)
                last = e
                if code in (400, 403):
                    continue
                if code in (429, 500, 502, 503, 504):
                    continue
            except Exception as e:  # noqa: BLE001
                _log(model, i, time.time() - t0, f'err:{type(e).__name__}', 0)
                last = e
    raise RuntimeError(f'제미나이 호출 전부 실패: {last}')


def _parse_json(txt: str) -> dict:
    i, j = txt.find('{'), txt.rfind('}')
    if i >= 0 and j > i:
        txt = txt[i:j + 1]
    return json.loads(txt)


def _log(model: str, ki: int, secs: float, status: str, n: int) -> None:
    p = Path('/workspace/work/shorts_hq/out/director/calls.jsonl')
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('a') as f:
        f.write(json.dumps({'t': time.strftime('%F %T'), 'model': model, 'key': ki,
                            'secs': round(secs, 1), 'status': status, 'chars': n}, ensure_ascii=False) + '\n')
