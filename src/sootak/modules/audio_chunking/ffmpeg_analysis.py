import subprocess


def probe_media_duration(input_path: str, *, ffprobe_binary: str = "ffprobe") -> float:
    """Read container duration without decoding or retaining PCM samples."""
    command = [
        ffprobe_binary,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        input_path,
    ]
    completed = subprocess.run(command, check=False, capture_output=True, text=True, timeout=15)
    if completed.returncode != 0:
        raise ValueError(completed.stderr.strip() or "ffprobe failed to read media duration")
    try:
        return max(0.0, float(completed.stdout.strip()))
    except ValueError as exc:
        raise ValueError("ffprobe returned an invalid media duration") from exc
