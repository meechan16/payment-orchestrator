# Demo video

`concord-demo.mp4` is a real recording of the dashboard and review screen, with an AI voiceover. It predates the current look of both screens.

How it was made:

1. The app ran locally in one-process mode (`python -m app.serve` with `DEMO_MODE`, `EMBEDDED_WORKER` and `EMBEDDED_MOCKS` on, port 8800) against an empty database. To keep the video short it used `PROVIDER_TIMEOUT=1`, `BACKOFF_CAP=1.5` and `BREAKER_OPEN=20`; everything else was default.
2. The narration in [`source/lines.json`](source/lines.json) was spoken by [Kokoro](https://github.com/hexgrad/kokoro) (`kokoro-onnx`, voice `af_heart`), one clip per scene.
3. [`source/rec.js`](source/rec.js) drove Chromium with Playwright: it clicks the real buttons and fault switches, holds each scene for as long as its clip, and writes each scene's start time. [`source/outro.html`](source/outro.html) is the last slide, showing `docs/img/grafana.png`.
4. ffmpeg placed each clip at its scene's start and encoded H.264 + AAC. `demo-preview.gif` is 14 seconds from the "takes the money, loses the reply" scene.

Nothing in the video is staged: the counters, retries and timelines are what the system did during the recording, and the run ended with 0 payments charged twice and a balanced ledger.
