"""Speak each line of lines.json with Kokoro: python speak.py <model dir> <output dir>. Writes <scene>.wav and durations.json."""
import json
import sys
from pathlib import Path

import soundfile
from kokoro_onnx import Kokoro

models, out = Path(sys.argv[1]), Path(sys.argv[2])
voice = Kokoro(str(models / "kokoro-v1.0.onnx"), str(models / "voices-v1.0.bin"))
durations = {}
for scene, text in json.loads((Path(__file__).parent / "lines.json").read_text()):
    samples, rate = voice.create(text, voice="af_heart", speed=1.0, lang="en-us")
    soundfile.write(out / f"{scene}.wav", samples, rate)
    durations[scene] = len(samples) / rate
(out / "durations.json").write_text(json.dumps(durations))
