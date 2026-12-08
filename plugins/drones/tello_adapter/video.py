import asyncio
import logging
import shutil
import socket
from contextlib import suppress

from ump.core.clock import ClockProvider

from .tello_io import listen_udp, receive_udp

logger = logging.getLogger(__name__)
SOI, EOI = b"\xff\xd8", b"\xff\xd9"
MAX_JPEG_BYTES = 2_000_000
MAX_PIPE_BUFFER_BYTES = 256 * 1024


def find_ffmpeg() -> str | None:
    return shutil.which("ffmpeg") or shutil.which("/opt/homebrew/bin/ffmpeg")


class TelloVideo:
    def __init__(self, host: str, port: int, clock: ClockProvider) -> None:
        self.host = host
        self.port = port
        self.clock = clock
        self.latest: bytes | None = None
        self.latest_at: float | None = None
        self._buffer = bytearray()
        self._socket: socket.socket | None = None
        self._process: asyncio.subprocess.Process | None = None
        self._feed: asyncio.Task[None] | None = None
        self._reader: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return (
            self._process is not None and self._process.returncode is None
            and self._reader is not None and not self._reader.done()
            and self._feed is not None and not self._feed.done()
        )

    async def start(self, ffmpeg: str) -> None:
        sock = self._socket = listen_udp(self.port)
        self._process = await asyncio.create_subprocess_exec(
            ffmpeg, "-hide_banner", "-loglevel", "error", "-probesize", "32768", "-analyzeduration", "0",
            "-fflags", "nobuffer", "-flags", "low_delay", "-f", "h264", "-i", "pipe:0",
            "-an", "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "6",
            "-r", "12", "pipe:1", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        writer, reader = self._process.stdin, self._process.stdout
        assert writer is not None and reader is not None
        self._feed = asyncio.create_task(self._write_video(sock, writer))
        self._reader = asyncio.create_task(self._read_jpegs(reader))

    async def _write_video(self, sock: socket.socket, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                packet, source = await receive_udp(sock, 65535)
                if writer.is_closing():
                    return
                # 不等待解码器腾出管道空间，让 UDP 接收继续前进。
                if source[0] == self.host and writer.transport.get_write_buffer_size() <= MAX_PIPE_BUFFER_BYTES:
                    writer.write(packet)
        except OSError as exc:
            logger.warning("Tello 图传输入中断：%s", exc)

    async def _read_jpegs(self, reader: asyncio.StreamReader) -> None:
        while chunk := await reader.read(64 * 1024):
            self.feed_jpegs(chunk)
        logger.debug("Tello 图传输出已关闭")

    def feed_jpegs(self, chunk: bytes) -> None:
        self._buffer.extend(chunk)
        while True:
            start = self._buffer.find(SOI)
            if start < 0:
                # 标记的 0xff 和第二个字节可能分属两次读取。
                del self._buffer[:-1]
                return
            end = self._buffer.find(EOI, start + len(SOI))
            if end < 0:
                del self._buffer[:start]
                if len(self._buffer) > MAX_JPEG_BYTES:
                    del self._buffer[:-1]
                return
            self.latest = bytes(self._buffer[start:end + len(EOI)])
            self.latest_at = self.clock.now()
            del self._buffer[:end + len(EOI)]

    async def close(self) -> None:
        if self._feed is not None:
            self._feed.cancel()
            with suppress(asyncio.CancelledError):
                await self._feed
        if self._socket is not None:
            self._socket.close()
            self._socket = None
        if self._process is not None:
            if self._process.stdin is not None:
                self._process.stdin.close()
            if self._process.returncode is None:
                with suppress(ProcessLookupError):
                    self._process.terminate()
                try:
                    await asyncio.wait_for(self._process.wait(), 1.0 / self.clock.time_scale())
                except TimeoutError:
                    with suppress(ProcessLookupError):
                        self._process.kill()
                    await self._process.wait()
        if self._reader is not None:
            await self._reader
        self.latest = None
        self.latest_at = None
        self._buffer.clear()
