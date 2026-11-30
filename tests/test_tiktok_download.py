"""TikTok проходит общий загрузчик и проверку новых границ."""

import json
import shutil
from fractions import Fraction
from pathlib import Path
from unittest.mock import Mock

import av
import pytest
from test_download_video_format import _video

import protogen_delta.services.media_download_worker as worker
from protogen_delta.services.download_compression import (
    compress_download,
    prepare_download,
)
from protogen_delta.services.download_errors import DownloadFailure
from protogen_delta.services.media_download import validate_media_url


@pytest.mark.parametrize("sound", [True, False])
def test_tiktok_extractor_download_and_prepare(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sound: bool
) -> None:
    import yt_dlp  # type: ignore[import-untyped]
    from yt_dlp.extractor.tiktok import TikTokIE  # type: ignore[import-untyped]

    source = tmp_path / "source.mp4"
    _video(source, sound=sound)
    output = tmp_path / "download"
    output.mkdir()
    info = {
        "id": "6742501081818877190",
        "title": "Тест TikTok",
        "duration": 1200,
        "formats": [
            {
                "format_id": "mp4",
                "url": "https://cdn.example.test/video.mp4",
                "ext": "mp4",
                "vcodec": "h264",
                "acodec": "aac" if sound else "none",
            }
        ],
    }
    monkeypatch.setattr(TikTokIE, "_real_extract", lambda self, url: info)
    monkeypatch.setattr(
        yt_dlp.YoutubeDL,
        "process_info",
        lambda self, selected: shutil.copyfile(source, output / "video.mp4"),
    )
    url = "https://www.tiktok.com/@patroxofficial/video/6742501081818877190"
    assert validate_media_url(url) == url
    worker.download_one(output, url)
    assert not json.loads((output / "result.json").read_text("utf-8"))["animation"]
    worker.prepare_upload(output)
    with av.open(str(output / "telegram.mp4")) as result:
        assert next(result.decode(video=0)) is not None
        assert bool(result.streams.audio) is sound


def test_tiktok_duration_and_transfer_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import yt_dlp

    downloader = Mock()
    downloader.__enter__ = Mock(return_value=downloader)
    downloader.__exit__ = Mock(return_value=None)
    downloader.extract_info.return_value = {"duration": 1201}
    factory = Mock(return_value=downloader)
    monkeypatch.setattr(yt_dlp, "YoutubeDL", factory)
    with pytest.raises(DownloadFailure, match="too_long"):
        worker.download_one(tmp_path, "https://vm.tiktok.com/example/")
    downloader.process_info.assert_not_called()
    options = factory.call_args.args[0]
    assert options["max_filesize"] == 300 * 1024**2
    hook = options["progress_hooks"][0]
    hook({"downloaded_bytes": 300 * 1024**2})
    with pytest.raises(DownloadFailure, match="too_large"):
        hook({"downloaded_bytes": 300 * 1024**2 + 1})


@pytest.mark.parametrize("compress", [False, True])
def test_real_twenty_minute_container_is_not_truncated(
    tmp_path: Path, compress: bool
) -> None:
    source, target = tmp_path / "long.mp4", tmp_path / "prepared.mp4"
    with av.open(str(source), "w") as output:
        stream = output.add_stream("libx264", rate=1)
        stream.width, stream.height, stream.pix_fmt = 64, 48, "yuv420p"
        for pts in range(1200):
            frame = av.VideoFrame(64, 48, "yuv420p")
            for plane in frame.planes:
                plane.update(bytes(plane.buffer_size))
            frame.pts, frame.time_base = pts, Fraction(1, 1)
            for packet in stream.encode(frame):
                output.mux(packet)
        for packet in stream.encode(None):
            output.mux(packet)
    (compress_download if compress else prepare_download)(source, target)
    with av.open(str(target)) as result:
        assert result.duration is not None
        assert 1199 <= result.duration / av.time_base <= 1200
        frames = list(result.decode(video=0))
        assert len(frames) == 1200
        assert frames[-1].time is not None and frames[-1].time >= 1199
