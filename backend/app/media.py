"""FFmpeg wrappers used by the worker. Uploaded files are untrusted, so formats, protocols and run time
are all restricted (a crafted playlist could otherwise make FFmpeg open other files or URLs)."""
import asyncio
import json
from pathlib import Path

SAFE_INPUT = ("-protocol_whitelist", "file", "-format_whitelist", "mov,mp4,matroska,webm")


class InvalidMedia(Exception):
    """The file itself is unusable, so retrying cannot help."""


async def _run(*args: str, timeout_seconds: int = 60) -> bytes:
    process = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, _ = await asyncio.wait_for(process.communicate(), timeout_seconds)
    except TimeoutError as exc:
        process.kill()
        await process.wait()
        raise InvalidMedia("The video took too long to process.") from exc
    if process.returncode != 0:
        raise InvalidMedia("The file is not a readable video.")
    return out


async def probe_duration(path: Path) -> float | None:
    """Check there is a real video stream. Returns the duration, or None if the file does not state one."""
    out = await _run(
        "ffprobe", "-v", "error", *SAFE_INPUT,
        "-show_entries", "format=duration:stream=codec_type", "-of", "json", str(path),
    )  # fmt: skip
    data = json.loads(out)
    if not any(stream.get("codec_type") == "video" for stream in data.get("streams", [])):
        raise InvalidMedia("The file has no video track.")
    try:
        return round(float(data["format"]["duration"]), 1)
    except (KeyError, ValueError):
        return None


async def make_thumbnail(path: Path, duration: float | None) -> bytes:
    position = min(1.0, (duration or 0) / 2)
    target = path.with_suffix(".jpg")
    await _run(
        "ffmpeg", "-v", "error", *SAFE_INPUT, "-ss", f"{position:.2f}", "-i", str(path),
        "-frames:v", "1", "-vf", "scale='min(720,iw)':-2", "-q:v", "4", "-y", str(target),
    )  # fmt: skip
    if not target.exists():
        raise InvalidMedia("No frame could be read from the video.")
    return target.read_bytes()
