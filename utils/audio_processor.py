from pathlib import Path
import subprocess
from urllib.parse import parse_qs, urlsplit
import re
import wave

from pydub import AudioSegment


def youtube_video_url(source: str) -> str:
    """Accept individual YouTube videos and discard playlist parameters."""
    url = urlsplit(source.strip())
    video_id = ""
    if url.scheme in ("http", "https") and url.netloc.lower() in (
        "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
    ):
        if url.netloc.lower() == "youtu.be":
            video_id = url.path.strip("/")
        elif url.path.rstrip("/") == "/watch":
            video_id = parse_qs(url.query).get("v", [""])[0]
        elif url.path.startswith(("/shorts/", "/live/")):
            video_id = url.path.split("/")[2]

    if not re.fullmatch(r"[\w-]{11}", video_id, flags=re.ASCII):
        raise ValueError("Enter a link to an individual YouTube video.")
    return f"https://www.youtube.com/watch?v={video_id}"


def download_youtube_audio(url: str, work_dir: Path) -> Path:
    import yt_dlp

    source = youtube_video_url(url)
    options = {
        "format": "bestaudio/best",
        "outtmpl": str(work_dir / "recording.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "wav"}],
    }
    with yt_dlp.YoutubeDL(options) as downloader:
        downloader.download([source])
    return work_dir / "recording.wav"


def convert_to_wav(input_path: str, output_path: Path) -> Path:
    max_seconds = 3600
    try:
        subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-y",
                "-protocol_whitelist", "file",
                "-format_whitelist", "mp3,mov,matroska,ogg,flac,aiff,wav",
                "-i", str(Path(input_path).resolve()), "-map", "0:a:0", "-threads", "2",
                "-t", str(max_seconds + 1), "-ac", "1", "-ar", "16000",
                "-c:a", "pcm_s16le", str(output_path),
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=300,
        )
    except FileNotFoundError as error:
        raise ValueError("Install FFmpeg to analyze recordings.") from error
    except subprocess.CalledProcessError as error:
        raise ValueError("Could not read an audio track from this recording.") from error
    except subprocess.TimeoutExpired as error:
        raise ValueError("Audio conversion exceeded the processing time limit.") from error
    with wave.open(str(output_path), "rb") as audio:
        if audio.getnframes() > max_seconds * audio.getframerate():
            raise ValueError("Recordings must be 60 minutes or shorter.")
    return output_path


def chunk_audio(wav_path: Path, chunk_minutes: int = 10) -> list:
    if chunk_minutes <= 0:
        raise ValueError("Chunk duration must be positive.")
    with wav_path.open("rb") as source:
        audio = AudioSegment.from_wav(source)
    chunk_ms = chunk_minutes * 60 * 1000
    chunks = []
    for index, start in enumerate(range(0, len(audio), chunk_ms)):
        path = wav_path.with_name(f"chunk-{index}.wav")
        audio[start:start + chunk_ms].export(path, format="wav").close()
        chunks.append(str(path))
    return chunks


def process_input(source: str, work_dir: Path) -> list:
    if source.lower().startswith(("http://", "https://")):
        source = str(download_youtube_audio(source, work_dir))
    wav_path = convert_to_wav(source, work_dir / "normalized.wav")
    chunks = chunk_audio(wav_path)
    if not chunks:
        raise ValueError("The recording does not contain any audio.")
    return chunks
