# Demo video

`concord-demo.mp4` is a real recording of the payments page and the review page, with an AI voiceover.

How it was made:

1. The app ran locally in one-process mode (`python -m app.serve` with `DEMO_MODE`, `EMBEDDED_WORKER` and `EMBEDDED_MOCKS` on, port 8800) against an empty database. To keep the video short it used `PROVIDER_TIMEOUT=1`, `BACKOFF_CAP=1.5` and `BREAKER_OPEN=20`; everything else was default.
2. The narration in [`source/lines.json`](source/lines.json) was spoken by [Kokoro](https://github.com/hexgrad/kokoro) (`kokoro-onnx`, voice `af_heart`), one clip per scene, by [`source/speak.py`](source/speak.py).
3. [`source/rec.js`](source/rec.js) drove a full-screen Chromium with Playwright on a 1920x1200 virtual display (Xvfb) while ffmpeg recorded that display to `raw.mkv`. It clicks the real buttons and fault switches, holds each scene for as long as its clip, draws a mouse pointer, and writes each scene's start time. [`source/outro.html`](source/outro.html) is the last slide, showing `docs/img/grafana.png`.
4. [`source/cut.py`](source/cut.py) placed each clip in its scene and encoded H.264 + AAC with ffmpeg. `demo-preview.gif` is 14 seconds from the "takes the money, loses the reply" scene.

The recording command, started just before `rec.js` and stopped after it (the wall-clock timestamps are what lines the sound up):

```
ffmpeg -f x11grab -framerate 25 -draw_mouse 0 -video_size 1920x1200 -use_wallclock_as_timestamps 1 -copyts -i :77 -c:v libx264 -preset ultrafast -qp 12 raw.mkv
```

Nothing in the video is staged: the counters, retries and timelines are what the system did during the recording, and the run ended with 0 payments charged twice and a balanced ledger.
