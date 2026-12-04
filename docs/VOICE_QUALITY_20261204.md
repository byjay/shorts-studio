# 코맹맹이 음질 — 원인 실측과 수정 (2026-12-04)

기존 `busan-jeju-aerial-long.mp4` 나레이션이 "코맹맹이"로 들린 원인을 스펙트럼으로 쟀다.

## 측정 (24 kHz 모노, 4096 FFT 평균)

| 파일 | f99 (에너지 99% 상한) | 2–4 kHz 비중 | 4–8 kHz | 300 Hz 이하 |
|---|---|---|---|---|
| 기존 합성 `out/busan-jeju/voice/l1.wav` | **650 Hz** | 0.01 % | 0.003 % | **75.8 %** |
| 기존 레퍼런스 `voices/bong_clean/hook.wav` | 2 203 Hz | 1.30 % | 0.255 % | 49.0 % |
| 통화 원본 최고 구간(2-4k 에너지 최대) | 3 428–3 756 Hz | 4.3–5.2 % | 0.35–0.61 % | 27–34 % |
| 새 레퍼런스 `bong_clean2/explain.wav` | 3 627 Hz | 1.90 % | 0.648 % | 33.7 % |
| **새 합성 `voice-test-v2.m4a` 낱줄** | **4 008–8 332 Hz** | **2.2–5.7 %** | 0.9–2.0 % | 8–11 % |

## 원인

1. **레퍼런스 대역이 좁았다** — 기존 프로필 구간은 f99 2.2 kHz. 통화 코덱(협대역)에서
   온 소리라 3–4 kHz 이후가 없고, 150 Hz 이하 럼블이 에너지의 절반을 차지했다.
   제로샷 복제는 이 스펙트럼 기울기를 그대로 따라가서 출력이 더 먹먹해졌다(f99 650 Hz).
2. **후처리 체인** `highpass 100 + afftdn(nr=14, nf=-28) + agate` — `nf=-28` 은 말소리
   고역을 잡음으로 간주해 지운다(같은 소스에 걸면 2–4 kHz 0.16 % → 0.02 %).
3. **10자 안팎 분할 합성** — 조각 경계마다 호흡이 끊겼다.

## 수정

- 레퍼런스 재선별: 9개 통화(1시간 32분)를 6초 창·1초 간격으로 훑어 2.5–3.8 kHz 대역
  에너지가 가장 큰 구간을 골랐다. 화자 확인은 MFCC 평균/표준 코사인(기존 프로필 1.0 기준
  0.964, 다른 화자(여성)는 0.782).
- 레퍼런스 정리: `highpass 80 + 200 Hz -2 dB + 2.6 kHz +3.5 dB + 5.2 kHz 쉘프 +2.5 dB + loudnorm -19`.
- 합성 후처리(`clean_speech_af`): `highpass 80 + 240 Hz -1.5 dB + 3 kHz +1.5 dB + loudnorm`.
  `afftdn`·`agate` 는 기본 OFF(필요할 때만, `nf=-50`).
- 조각 사이 쉼: 문장부호 뒤 0.28 s, 그 외 0.12 s.

## 재현

```bash
# 1) 레퍼런스 (통화 원본에서 2036 s 부터 7 s)
ffmpeg -ss 2036 -t 7 -i <call.m4a> -ac 1 -ar 24000 raw.wav
ffmpeg -i raw.wav -af "highpass=f=80,equalizer=f=200:t=q:w=1.1:g=-2,\
equalizer=f=2600:t=q:w=1.2:g=3.5,equalizer=f=5200:t=h:w=2500:g=2.5,\
loudnorm=I=-19:TP=-2:LRA=9" -ac 1 -ar 24000 voices/bong_clean2/explain.wav
# 2) ASR로 레퍼런스 대본 채우기(정확한 원문이 없을 때)
crispasr -m models/tts/sensevoice-small-f16.gguf --backend sensevoice -l ko explain.wav
```

## 남은 한계 (정직하게)

- 원천이 통화(협대역)라 4 kHz 위는 복원되지 않는다. 새 출력도 f99 ≈ 4 kHz 에서 꺾인다.
- 이 박스(2.5 GB, 300 s/프로세스)에서 10자 넘는 조각은 `hift_decode alloc_graph failed`
  로 죽는다. 3글자짜리('앞으로')도 모델이 늘어져 실패했다 — 조각은 6–10자로 손으로 잡는다.
- 비교용 대안: `edge-tts ko-KR-InJoonNeural`(24 kHz 전대역, 목소리 복제 아님).
