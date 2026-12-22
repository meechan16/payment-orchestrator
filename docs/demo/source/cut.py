"""Cut the recording and lay the narration over it: python cut.py <folder with raw.mkv, marks.json and the clips> <output.mp4>."""
import json
import subprocess
import sys
from pathlib import Path

work, out = Path(sys.argv[1]), sys.argv[2]
LATE = {"review": 3.4}  # seconds: this scene waits for the app, so speak in the middle of it
marks = json.loads((work / "marks.json").read_text())
scenes = list(json.loads((work / "durations.json").read_text()))
raw = str(work / "raw.mkv")
probe = ["ffprobe", "-v", "error", "-show_entries", "format=start_time", "-of", "csv=p=0", raw]
began = float(subprocess.run(probe, capture_output=True, text=True, check=True).stdout)  # noqa: S603  wall clock, like marks.epoch
offset, start, length = marks["epoch"] - began, marks["start"], marks["end"] - marks["start"]

args = ["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{offset + start:.3f}", "-i", raw]
for scene in scenes:
    args += ["-i", str(work / f"{scene}.wav")]
begins = [int((marks[s] - start + LATE.get(s, 0) + 0.25) * 1000) for s in scenes]
delays = [f"[{i}]aresample=48000,adelay={ms}[a{i}]" for i, ms in enumerate(begins, 1)]
voices = "".join(f"[a{i}]" for i in range(1, len(scenes) + 1))
mix = f"{voices}amix=inputs={len(scenes)}:normalize=0,loudnorm=I=-16:TP=-1.5,aresample=48000,apad[a]"
args += ["-filter_complex", ";".join([*delays, mix, "[0:v]fps=25,setpts=PTS-STARTPTS[v]"]), "-map", "[v]", "-map", "[a]",
         "-t", f"{length:.3f}", "-c:v", "libx264", "-preset", "slow", "-crf", "20", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", out]
subprocess.run(args, check=True)  # noqa: S603
