import re
import subprocess

from sootak.modules.audio_chunking.config import ChunkConfig
from sootak.modules.audio_chunking.planner import CandidateBoundary


SILENCE_START_RE = re.compile(r"silence_start:\s*([0-9.]+)")
SILENCE_END_RE = re.compile(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)")


def run_silence_analysis(input_path: str, config: ChunkConfig) -> tuple[list[CandidateBoundary], float]:
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-i",
        input_path,
        "-af",
        (
            f"aformat=channel_layouts=mono,"
            f"aresample={config.analysis_sample_rate},"
            f"silencedetect=noise={config.silence_noise_db}dB:"
            f"d={config.silence_min_duration_sec}"
        ),
        "-f",
        "null",
        "-",
    ]

    proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
    stderr = proc.stderr
    candidates = parse_silence_candidates(stderr)
    duration = parse_total_duration(stderr)
    return candidates, duration


def parse_silence_candidates(log_text: str) -> list[CandidateBoundary]:
    starts = SILENCE_START_RE.findall(log_text)
    ends = SILENCE_END_RE.findall(log_text)

    candidates: list[CandidateBoundary] = []
    for value in starts:
        t = float(value)
        candidates.append(CandidateBoundary(time_sec=t, confidence=0.6, source="silence"))
    for end, duration in ends:
        t = float(end)
        d = float(duration)
        confidence = min(1.0, 0.5 + min(0.4, d / 10.0))
        candidates.append(CandidateBoundary(time_sec=t, confidence=confidence, source="silence"))

    unique = {(c.time_sec, c.source): c for c in candidates}
    return sorted(unique.values(), key=lambda c: c.time_sec)


def parse_total_duration(log_text: str) -> float:
    marker = "Duration: "
    start = log_text.find(marker)
    if start < 0:
        raise ValueError("could not parse duration from ffmpeg output")
    raw = log_text[start + len(marker) : start + len(marker) + 11]
    hh, mm, ss = raw.split(":")
    return int(hh) * 3600 + int(mm) * 60 + float(ss)
