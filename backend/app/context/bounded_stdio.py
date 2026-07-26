"""Size-bounded MCP stdio client transport.

The upstream MCP stdio transport accumulates a complete newline-delimited frame
before parsing it. Context sources are administrator configured but their
content is still untrusted, so this transport enforces a byte limit before a
JSON-RPC response can be materialized by Pydantic.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TextIO, cast

import anyio
import mcp.types as types
from anyio.abc import Process
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream
from mcp import StdioServerParameters
from mcp.client.stdio import get_default_environment
from mcp.os.posix.utilities import terminate_posix_process_tree
from mcp.os.win32.utilities import (
    FallbackProcess,
    create_windows_process,
    get_windows_executable_command,
    terminate_windows_process_tree,
)
from mcp.shared.message import SessionMessage

_PROCESS_TERMINATION_TIMEOUT_SECONDS = 2.0
_CHILD_ERROR_SINK = cast(TextIO, subprocess.DEVNULL)


class StdioWireProtocolError(RuntimeError):
    """Safe error raised for a malformed or oversized child response."""


class StdioWireFrameTooLargeError(StdioWireProtocolError):
    """Raised before an oversized JSON-RPC frame is decoded or parsed."""


def _executable_command(command: str) -> str:
    if sys.platform == "win32":
        return get_windows_executable_command(command)
    return command


async def _open_process(
    server: StdioServerParameters,
) -> Process | FallbackProcess:
    environment = get_default_environment()
    if server.env is not None:
        environment.update(server.env)
    command = _executable_command(server.command)
    if sys.platform == "win32":
        return await create_windows_process(
            command,
            server.args,
            environment,
            _CHILD_ERROR_SINK,
            server.cwd,
        )
    return await anyio.open_process(
        [command, *server.args],
        env=environment,
        stderr=_CHILD_ERROR_SINK,
        cwd=server.cwd,
        start_new_session=True,
    )


async def _terminate_process(process: Process | FallbackProcess) -> None:
    if sys.platform == "win32":
        await terminate_windows_process_tree(
            process,
            _PROCESS_TERMINATION_TIMEOUT_SECONDS,
        )
        return
    assert isinstance(process, Process)
    await terminate_posix_process_tree(
        process,
        _PROCESS_TERMINATION_TIMEOUT_SECONDS,
    )


def _take_bounded_frames(
    buffer: bytearray,
    chunk: bytes,
    *,
    maximum_frame_bytes: int,
) -> list[bytes]:
    """Append one pipe chunk and return complete frames without over-allocation."""

    frames: list[bytes] = []
    start = 0
    while start < len(chunk):
        newline = chunk.find(b"\n", start)
        stop = len(chunk) if newline == -1 else newline
        segment = chunk[start:stop]
        if len(buffer) + len(segment) > maximum_frame_bytes:
            raise StdioWireFrameTooLargeError(
                "The MCP context source exceeded the stdio frame limit."
            )
        buffer.extend(segment)
        if newline == -1:
            break
        frames.append(bytes(buffer))
        buffer.clear()
        start = newline + 1
    return frames


@asynccontextmanager
async def bounded_stdio_client(
    server: StdioServerParameters,
    *,
    maximum_frame_bytes: int,
) -> AsyncIterator[
    tuple[
        MemoryObjectReceiveStream[SessionMessage | Exception],
        MemoryObjectSendStream[SessionMessage],
    ]
]:
    """Connect to a stdio server and reject oversized frames before JSON parsing."""

    if maximum_frame_bytes <= 0:
        raise ValueError("maximum_frame_bytes must be positive")

    read_stream_writer: MemoryObjectSendStream[SessionMessage | Exception]
    read_stream: MemoryObjectReceiveStream[SessionMessage | Exception]
    read_stream_writer, read_stream = anyio.create_memory_object_stream(0)

    write_stream: MemoryObjectSendStream[SessionMessage]
    write_stream_reader: MemoryObjectReceiveStream[SessionMessage]
    write_stream, write_stream_reader = anyio.create_memory_object_stream(0)

    try:
        process = await _open_process(server)
    except OSError:
        await read_stream.aclose()
        await write_stream.aclose()
        await read_stream_writer.aclose()
        await write_stream_reader.aclose()
        raise

    wire_error: StdioWireProtocolError | None = None
    transport_error: Exception | None = None

    async def stdout_reader() -> None:
        nonlocal transport_error, wire_error
        assert process.stdout is not None
        buffer = bytearray()
        try:
            async with read_stream_writer:
                async for chunk in process.stdout:
                    for frame in _take_bounded_frames(
                        buffer,
                        chunk,
                        maximum_frame_bytes=maximum_frame_bytes,
                    ):
                        if not frame:
                            raise StdioWireProtocolError(
                                "The MCP context source returned an empty stdio frame."
                            )
                        try:
                            message = types.JSONRPCMessage.model_validate_json(frame)
                        except Exception as error:
                            raise StdioWireProtocolError(
                                "The MCP context source returned invalid JSON-RPC."
                            ) from error
                        await read_stream_writer.send(SessionMessage(message))
                if buffer:
                    raise StdioWireProtocolError(
                        "The MCP context source terminated during a JSON-RPC frame."
                    )
        except StdioWireProtocolError as error:
            wire_error = error
            await _terminate_process(process)
        except anyio.ClosedResourceError:
            pass
        except Exception as error:
            transport_error = error

    async def stdin_writer() -> None:
        assert process.stdin is not None
        try:
            async with write_stream_reader:
                async for session_message in write_stream_reader:
                    serialized = session_message.message.model_dump_json(
                        by_alias=True,
                        exclude_none=True,
                    )
                    await process.stdin.send(
                        (serialized + "\n").encode(
                            encoding=server.encoding,
                            errors=server.encoding_error_handler,
                        )
                    )
        except (anyio.BrokenResourceError, anyio.ClosedResourceError):
            pass

    body_error: BaseException | None = None
    async with process:
        reader_task = asyncio.create_task(stdout_reader())
        writer_task = asyncio.create_task(stdin_writer())
        try:
            yield read_stream, write_stream
        except BaseException as error:
            body_error = error
        finally:
            if process.stdin is not None:
                try:
                    await process.stdin.aclose()
                except Exception:
                    pass
            try:
                with anyio.fail_after(_PROCESS_TERMINATION_TIMEOUT_SECONDS):
                    await process.wait()
            except TimeoutError:
                await _terminate_process(process)
            except ProcessLookupError:
                pass
            await read_stream.aclose()
            await write_stream.aclose()
            await read_stream_writer.aclose()
            await write_stream_reader.aclose()
            reader_task.cancel()
            writer_task.cancel()
            await asyncio.gather(reader_task, writer_task, return_exceptions=True)

    if wire_error is not None:
        raise wire_error from body_error
    if body_error is not None:
        raise body_error
    if transport_error is not None:
        raise transport_error
