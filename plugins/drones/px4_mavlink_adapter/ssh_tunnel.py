import asyncio
import os
import shlex
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import SshConnection

SSH_COMMAND = ("ssh",)
REMOTE_SCRIPT = Path(__file__).with_name("ssh_serial_remote.py")

ASKPASS_SCRIPT = """#!/bin/sh
[ -z "$SSH_ASKPASS_PROMPT" ] || exit 1
exec "$UMP_SSH_PYTHON" -c '
import os, socket, sys
with socket.socket(socket.AF_UNIX) as channel:
    channel.connect(os.environ["UMP_SSH_ASKPASS_SOCKET"])
    with channel.makefile("rb") as stream:
        sys.stdout.buffer.write(stream.read())
'
"""


@asynccontextmanager
async def ssh_askpass_env(password: str) -> AsyncIterator[dict[str, str] | None]:
    if not password:
        yield None
        return

    # askpass 只通过权限受限的本机 socket 取一次密码，子进程的环境和参数只持有路径。
    secret = password.encode() + b"\n"
    with TemporaryDirectory(prefix="ump-ssh-", dir="/tmp") as directory:
        address = Path(directory) / "password.sock"
        helper = Path(directory) / "askpass"
        helper.write_text(ASKPASS_SCRIPT, encoding="utf-8")
        helper.chmod(0o700)

        def reply(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            nonlocal secret
            writer.write(secret)
            secret = b""
            writer.close()

        async with await asyncio.start_unix_server(reply, path=address):
            yield {
                **os.environ, "SSH_ASKPASS": str(helper), "SSH_ASKPASS_REQUIRE": "force",
                "UMP_SSH_ASKPASS_SOCKET": str(address), "UMP_SSH_PYTHON": sys.executable,
            }


class SshTunnel:
    def __init__(
        self, process: asyncio.subprocess.Process, receive: Callable[[bytes], None],
        lost: Callable[[OSError], None],
    ) -> None:
        self.process = process
        self._receive = receive
        self._lost = lost
        self._closing = False
        self._stderr = asyncio.create_task(self._read_stderr())
        self._reader = asyncio.create_task(self._read())

    @classmethod
    async def open(
        cls, address: SshConnection, receive: Callable[[bytes], None], lost: Callable[[OSError], None],
        *, env: dict[str, str] | None = None,
    ) -> "SshTunnel":
        remote = shlex.join([
            "python3", "-u", "-c", REMOTE_SCRIPT.read_text(encoding="utf-8"),
            address.device, str(address.baud) if address.baud else "",
        ])
        auth = ["-o", "BatchMode=yes"] if env is None else [
            "-o", "BatchMode=no", "-o", "PreferredAuthentications=password",
            "-o", "PasswordAuthentication=yes", "-o", "NumberOfPasswordPrompts=1",
        ]
        process = await asyncio.create_subprocess_exec(
            *SSH_COMMAND, "-T", *auth, "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ConnectTimeout=5", "-p", str(address.port), "-l", address.user, "--", address.host, remote,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
        )
        return cls(process, receive, lost)

    async def _read_stderr(self) -> str:
        assert self.process.stderr is not None
        tail = b""
        while data := await self.process.stderr.read(1024):
            tail = (tail + data)[-4096:]
        return tail.decode(errors="replace").strip()

    async def _read(self) -> None:
        assert self.process.stdout is not None
        while data := await self.process.stdout.read(4096):
            if not self._closing:
                self._receive(data)
        code = await self.process.wait()
        detail = await self._stderr
        if not self._closing:
            self._lost(OSError(f"PX4 SSH 隧道已退出（{code}）" + (f"：{detail}" if detail else "")))

    def write(self, data: bytes) -> None:
        assert self.process.stdin is not None
        # 进程退出的原因由读协程汇总 stderr，避免管道先关闭时覆盖真实原因。
        if not self.process.stdin.is_closing():
            if self.process.stdin.transport.get_write_buffer_size() >= 65536:
                raise OSError("PX4 SSH 隧道发送缓冲区已满")
            self.process.stdin.write(data)

    def close(self) -> None:
        if not self._closing:
            self._closing = True
            assert self.process.stdin is not None
            self.process.stdin.close()
            with suppress(ProcessLookupError):
                self.process.terminate()

    async def wait_closed(self) -> None:
        self.close()
        try:
            await asyncio.wait_for(self.process.wait(), 0.5)
        except TimeoutError:
            with suppress(ProcessLookupError):
                self.process.kill()
            await self.process.wait()
        await self._reader
