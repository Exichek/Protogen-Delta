"""Одноразовый worker yt-dlp с проверкой адреса каждого соединения."""

import ipaddress
import json
import math
import re
import signal
import socket
import sys
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import av

from protogen_delta.services.download_compression import (
    MAX_UPLOAD_BYTES,
    compress_download,
    limit_compression_process,
    prepare_download,
)
from protogen_delta.services.download_errors import DownloadFailure, classify_failure
from protogen_delta.services.media_download import (
    _TWITTER_HOSTS,
    MAX_DOWNLOAD_BYTES,
    MAX_DOWNLOAD_SECONDS,
    directory_bytes,
    is_instagram_url,
    is_tiktok_url,
    is_youtube_url,
    validate_media_url,
)
from protogen_delta.services.media_remux import remux_streams
from protogen_delta.services.youtube_download import (
    allowed_deno_command,
    deno_binary,
    limit_extraction_process,
    youtube_options,
)


def require_public_address(address: Any) -> None:
    """Блокировать loopback/LAN даже после redirect или повторного DNS lookup."""
    if not isinstance(address, tuple) or len(address) < 2:
        raise OSError("Only public Internet sockets are allowed")
    try:
        ip = ipaddress.ip_address(address[0])
    except ValueError as error:
        raise OSError("An IP address is required at connect time") from error
    if not ip.is_global or getattr(ip, "ipv4_mapped", None) is not None:
        raise OSError("Non-public destination blocked")


def install_network_guard(runtime: str | None = None) -> None:
    """Системный audit hook работает только в отдельном worker-процессе."""

    def audit(event: str, arguments: tuple[Any, ...]) -> None:
        if event == "socket.connect":
            require_public_address(arguments[1])
        if (
            event in {"subprocess.Popen", "os.posix_spawn"}
            and len(arguments) >= 2
            and allowed_deno_command(arguments[0], arguments[1], runtime)
        ):
            return
        if event in {"subprocess.Popen", "os.system", "os.posix_spawn"}:
            raise OSError("External downloaders are disabled")

    sys.addaudithook(audit)
    socket.setdefaulttimeout(15)


class _SilentLogger:
    def __init__(self) -> None:
        self.failure_code: str | None = None

    def debug(self, message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        code = classify_failure(RuntimeError(message))
        if code != "unknown" and (self.failure_code is None or code != "formats"):
            self.failure_code = code

    def error(self, message: str) -> None:
        self.warning(message)


def _twitter_gif(info: dict[str, Any]) -> bool:
    """X передаёт GIF как MP4 без звука по пути tweet_video."""
    formats = [info, *(info.get("formats") or [])]
    for item in formats:
        url = item.get("url", "")
        if not isinstance(url, str):
            continue
        parsed = urlsplit(url)
        if (
            parsed.scheme == "https"
            and parsed.hostname == "video.twimg.com"
            and parsed.path.startswith("/tweet_video/")
            and parsed.path.endswith(".mp4")
        ):
            return True
    return False


def _twitter_public_video(downloader: Any, url: str) -> dict[str, Any] | None:
    """Получить первый публичный MP4 по ID поста, если X не вернул потоки."""
    from yt_dlp.networking import exceptions  # type: ignore[import-untyped]

    match = re.search(r"/(?:status|statuses)/([0-9]{1,25})/?$", urlsplit(url).path)
    if not match:
        return None
    post_id = match[1]
    try:
        with downloader.urlopen(
            f"https://api.fxtwitter.com/2/status/{post_id}"
        ) as response:
            body = response.read(1_048_577)
        if len(body) > 1_048_576:
            return None
        payload = json.loads(body)
    except exceptions.RequestError, OSError, ValueError:
        return None

    post = payload.get("status") if isinstance(payload, dict) else None
    if (
        not isinstance(post, dict)
        or post.get("type") != "status"
        or post.get("id") != post_id
    ):
        return None
    media = post.get("media")
    videos = media.get("videos") if isinstance(media, dict) else None
    if not isinstance(videos, list) or not videos or not isinstance(videos[0], dict):
        return None
    video = videos[0]
    source = video.get("url")
    if video.get("type") not in ("video", "gif") or not isinstance(source, str):
        return None
    try:
        parsed = urlsplit(source)
    except ValueError:
        return None
    if (
        parsed.scheme != "https"
        or parsed.netloc != "video.twimg.com"
        or not parsed.path.endswith(".mp4")
    ):
        return None
    duration = video.get("duration")
    if type(duration) not in (int, float):
        duration = None
    info = downloader.process_ie_result(
        {
            "id": post_id,
            "title": "Видео из X",
            "duration": duration,
            "webpage_url": url,
            "extractor": "twitter",
            "extractor_key": "Twitter",
            "formats": [{"url": source, "ext": "mp4", "protocol": "https"}],
        },
        download=False,
    )
    return info if isinstance(info, dict) else None


def _check_animation(directory: Path) -> None:
    """Проверить неизвестную длительность видео X по локальному файлу перед отправкой."""
    paths = [p for p in directory.glob("*.mp4") if p.is_file() and not p.is_symlink()]
    if len(paths) != 1 or not 0 < paths[0].stat().st_size <= MAX_DOWNLOAD_BYTES:
        raise ValueError("Expected one bounded animation")
    with av.open(str(paths[0]), options={"protocol_whitelist": "file"}) as video:
        duration = (video.duration or 0) / av.time_base
        if not math.isfinite(duration) or not 0 < duration <= MAX_DOWNLOAD_SECONDS:
            raise ValueError("Animation duration missing or too long")
        if len(video.streams.video) != 1 or video.streams.audio:
            raise ValueError("Animation must have one video and no audio")
        stream = video.streams.video[0]
        if (
            stream.codec_context.name != "h264"
            or not 0 < stream.width <= 4096
            or not 0 < stream.height <= 4096
        ):
            raise ValueError("Unsupported animation format")


def _check_instagram_duration(directory: Path) -> None:
    """Instagram может не отдавать длительность анонимно: проверить локальный файл."""
    paths = [
        path
        for path in directory.iterdir()
        if path.suffix.lower() in {".mp4", ".webm", ".mov", ".mkv"}
        and path.is_file()
        and not path.is_symlink()
    ]
    if len(paths) != 1 or paths[0].stat().st_size == 0:
        raise DownloadFailure("formats")
    if paths[0].stat().st_size > MAX_DOWNLOAD_BYTES:
        raise DownloadFailure("too_large")
    try:
        with av.open(str(paths[0]), options={"protocol_whitelist": "file"}) as video:
            duration = (video.duration or 0) / av.time_base
            if not video.streams.video or not math.isfinite(duration) or duration <= 0:
                raise DownloadFailure("formats")
            if duration > MAX_DOWNLOAD_SECONDS:
                raise DownloadFailure("too_long")
    except av.FFmpegError:
        raise DownloadFailure("formats") from None


def download_one(
    directory: Path,
    url: str,
    cookies: Path | None = None,
    *,
    limit_resources: bool = False,
) -> None:
    """Один AV-файл; сессия и локальный EJS разрешены только для YouTube."""
    from yt_dlp import YoutubeDL  # type: ignore[import-untyped]

    url = validate_media_url(url)
    twitter = urlsplit(url).hostname in _TWITTER_HOSTS
    youtube = is_youtube_url(url)
    instagram = is_instagram_url(url)

    def progress(status: dict[str, Any]) -> None:
        total = directory_bytes(directory)
        if (
            int(status.get("downloaded_bytes") or 0) > MAX_DOWNLOAD_BYTES
            or total > MAX_DOWNLOAD_BYTES
        ):
            raise DownloadFailure("too_large")

    diagnostics = _SilentLogger()
    options = {
        "outtmpl": str(directory / "video.%(ext)s"),
        "format": (
            # X, TikTok и Instagram могут не назвать кодеки прямого MP4 или не иметь
            # аудио. Реальный контейнер проверяется перед отправкой в Telegram.
            f"best[ext=mp4][protocol=https][filesize<=?{MAX_DOWNLOAD_BYTES}]"
            "[vcodec!=?none]/"
            f"best[ext=mp4][filesize<=?{MAX_DOWNLOAD_BYTES}][vcodec!=?none]"
            if twitter
            else (
                (
                    f"best[ext=mp4][protocol=https][filesize<=?{MAX_DOWNLOAD_BYTES}]"
                    "[vcodec!=?none]/"
                    if instagram or is_tiktok_url(url)
                    else ""
                )
                + f"best[ext=mp4][filesize<=?{MAX_DOWNLOAD_BYTES}][vcodec!=none][acodec!=none]/"
                f"bestvideo[ext=mp4][height<=720][filesize<=?{MAX_DOWNLOAD_BYTES}]"
                f"+bestaudio[ext=m4a][filesize<=?{MAX_DOWNLOAD_BYTES}]/"
                f"best[filesize<=?{MAX_DOWNLOAD_BYTES}][vcodec!=none][acodec!=none]"
            )
        ),
        "noplaylist": True,
        "playlist_items": "1",
        "max_filesize": MAX_DOWNLOAD_BYTES,
        "socket_timeout": 15,
        "retries": 1,
        "fragment_retries": 1,
        "concurrent_fragment_downloads": 1,
        "hls_prefer_native": True,
        "hls_use_mpegts": False,
        "fixup": "never",
        "quiet": True,
        "no_warnings": True,
        "logger": diagnostics,
        "progress_hooks": [progress],
        "proxy": "",
        "cachedir": False,
        "enable_file_urls": False,
        "ignore_no_formats_error": True,
    }
    if youtube:
        options.update(youtube_options())
    with ExitStack() as sessions:
        downloader = sessions.enter_context(YoutubeDL(options))
        try:
            info = downloader.extract_info(url, download=False)
        except Exception as error:
            if not (
                youtube
                and cookies
                and classify_failure(error) in {"login", "youtube_age", "youtube_bot"}
            ):
                raise
            diagnostics.failure_code = None
            downloader = sessions.enter_context(
                YoutubeDL({**options, "cookiefile": str(cookies)})
            )
            info = downloader.extract_info(url, download=False)
        else:
            if (
                youtube
                and cookies
                and diagnostics.failure_code in {"login", "youtube_age", "youtube_bot"}
                and not (
                    info
                    and any(
                        f.get("vcodec") not in {None, "none", "images"}
                        for f in info.get("formats", [])
                    )
                )
            ):
                diagnostics.failure_code = None
                downloader = sessions.enter_context(
                    YoutubeDL({**options, "cookiefile": str(cookies)})
                )
                info = downloader.extract_info(url, download=False)
        if twitter and info and info.get("_type") == "playlist":
            # A post may contain several videos; playlist_items=1 already
            # selects one. Explicit /video/N links select their own entry.
            entries = info.get("entries")
            if not isinstance(entries, (list, tuple)) or len(entries) != 1:
                raise ValueError("Expected one selected video from the X post")
            info = entries[0]
        if (
            twitter
            and info
            and info.get("formats") == []
            and not info.get("url")
            and not info.get("requested_formats")
            and diagnostics.failure_code in {None, "formats"}
        ):
            info = _twitter_public_video(downloader, url) or info
        if not info or info.get("_type", "video") != "video" or info.get("is_live"):
            raise ValueError("Not one recorded video")
        animation = twitter and _twitter_gif(info)
        duration = float(info.get("duration") or 0)
        missing_gif_duration = animation and info.get("duration") is None
        missing_instagram_duration = instagram and info.get("duration") is None
        if not (missing_gif_duration or missing_instagram_duration) and (
            not math.isfinite(duration) or not 0 < duration <= MAX_DOWNLOAD_SECONDS
        ):
            raise DownloadFailure(
                "too_long" if duration > MAX_DOWNLOAD_SECONDS else "formats"
            )
        formats = info.get("requested_formats")
        choices = info.get("formats")
        if isinstance(choices, list) and not formats and not info.get("url"):
            videos = [f for f in choices if f.get("vcodec") not in {"none", "images"}]
            too_large = bool(videos) and all(
                isinstance(f.get("filesize"), (int, float))
                and f["filesize"] > MAX_DOWNLOAD_BYTES
                for f in videos
            )
            if too_large:
                raise DownloadFailure("too_large")
            reported = getattr(diagnostics, "failure_code", None)
            if reported in {
                "youtube_age",
                "youtube_bot",
                "login",
                "unavailable",
                "runtime",
            }:
                raise DownloadFailure(reported)
            if youtube and (info.get("age_limit") or 0) >= 18:
                raise DownloadFailure("youtube_age")
            raise DownloadFailure("formats")
        if youtube and limit_resources:
            # EJS has finished. Restore strict AS limits before native parsing.
            limit_compression_process()
        if formats:
            if len(formats) != 2:
                raise ValueError("Expected exactly two AV streams")
            inputs = []
            for index, selected in enumerate(formats):
                stream_info = {**info, **selected}
                stream_info.pop("requested_formats", None)
                path = directory / f"input{index}.bin"
                success, _ = downloader.dl(str(path), stream_info)
                if not success:
                    raise ValueError("Stream download failed")
                inputs.append(path)
            remux_streams(inputs, directory / "video.mp4")
            for path in inputs:
                path.unlink()
        else:
            downloader.process_info(info)
        if animation:
            _check_animation(directory)
        if missing_instagram_duration:
            _check_instagram_duration(directory)
        (directory / "result.json").write_text(
            json.dumps(
                {
                    "title": str(info.get("title") or "Видео")[:150],
                    "animation": animation,
                }
            ),
            "utf-8",
        )


def prepare_upload(directory: Path) -> bool:
    """Подготовить воспроизводимый MP4 независимо от расширения и размера входа."""
    candidates = [
        item
        for item in directory.iterdir()
        if item.suffix.lower() in {".mp4", ".webm", ".mov", ".mkv"}
        and item.is_file()
        and not item.is_symlink()
    ]
    if len(candidates) != 1:
        raise ValueError("Expected one downloaded video")
    source = candidates[0]
    if source.stat().st_size == 0:
        raise DownloadFailure("formats")
    if source.stat().st_size > MAX_DOWNLOAD_BYTES:
        raise DownloadFailure("too_large")
    target = directory / (
        "prepared.mp4" if source.name == "telegram.mp4" else "telegram.mp4"
    )
    if source.stat().st_size > MAX_UPLOAD_BYTES:
        compress_download(source, target)
        compressed = True
    else:
        compressed = prepare_download(source, target)
    _write_upload_metadata(target)
    source.unlink()
    return compressed


def _write_upload_metadata(path: Path) -> None:
    """Данные Telegram берутся из готового файла в ограниченном worker."""
    with av.open(str(path), options={"protocol_whitelist": "file"}) as video:
        duration = (video.duration or 0) / av.time_base
        stream = video.streams.video[0]
        if not math.isfinite(duration) or not 0 < duration <= MAX_DOWNLOAD_SECONDS:
            raise ValueError("upload_duration")
        if not 0 < stream.width <= 4096 or not 0 < stream.height <= 4096:
            raise ValueError("upload_dimensions")
        stream.codec_context.thread_count = 2
        stream.thread_type = "SLICE"
        frame = next(video.decode(video=0), None)
        if frame is None:
            raise ValueError("upload_no_frames")
        image = frame.to_image()
        image.thumbnail((320, 320))
        thumbnail = path.parent / "thumbnail.jpg"
        image.save(thumbnail, format="JPEG", quality=85)
        if thumbnail.stat().st_size >= 200_000:
            raise ValueError("upload_thumbnail_size")
        (path.parent / "upload.json").write_text(
            json.dumps(
                {
                    "duration": math.ceil(duration),
                    "width": stream.width,
                    "height": stream.height,
                }
            ),
            "utf-8",
        )


def main() -> None:
    """Worker не выводит URL/секреты в лог; процесс сообщает только exit code."""
    directory = Path(sys.argv[1])
    try:
        youtube = is_youtube_url(sys.argv[2])
        install_network_guard(deno_binary() if youtube else None)
        if sys.platform != "win32":

            def terminate(signum: int, frame: Any) -> None:
                raise SystemExit(1)

            signal.signal(signal.SIGTERM, terminate)
        if youtube:
            limit_extraction_process()
        else:
            limit_compression_process()
        cookies = Path(sys.argv[3]) if len(sys.argv) == 4 and youtube else None
        download_one(directory, sys.argv[2], cookies, limit_resources=True)
        try:
            compressed = prepare_upload(directory)
        except DownloadFailure:
            raise
        except Exception:
            raise DownloadFailure("compression") from None
        metadata = json.loads((directory / "result.json").read_text("utf-8"))
        metadata["compressed"] = compressed
        (directory / "result.json").write_text(json.dumps(metadata), "utf-8")
    except Exception as error:
        (directory / "error.json").write_text(
            json.dumps({"error": classify_failure(error)}), "utf-8"
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
