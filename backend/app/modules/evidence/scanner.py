import socket
import struct
from dataclasses import dataclass
from typing import Protocol


class ScannerTechnicalError(RuntimeError):
    """Technical failure talking to malware scanner (retryable -> PROCESSING_FAILED)."""


class ScannerUnreachableError(ScannerTechnicalError):
    """Raised when ClamAV TCP endpoint cannot be reached on initial connect."""


@dataclass(frozen=True)
class ScanResult:
    """Normalized outcome of an antivirus stream scan."""

    status: str  # CLEAN | INFECTED | SKIPPED_DEV
    signature: str | None = None


class MalwareScanner(Protocol):
    """Interface for malware scanning implementations and test doubles."""

    def scan_file(self, file_path: str) -> ScanResult:
        """Scan the local file at ``file_path`` and return a normalized ScanResult."""
        ...


class ClamdScanner:
    """ClamAV ``clamd`` TCP ``INSTREAM`` scanner with strict size/timeout error handling."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        timeout_seconds: int = 120,
        chunk_size: int = 65536,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout_seconds = timeout_seconds
        self.chunk_size = chunk_size

    def scan_file(self, file_path: str) -> ScanResult:
        try:
            sock = socket.create_connection(
                (self.host, self.port), timeout=min(self.timeout_seconds, 10)
            )
        except OSError as exc:
            raise ScannerUnreachableError(
                f"ClamAV daemon at {self.host}:{self.port} is unreachable: {exc}"
            ) from exc

        try:
            sock.settimeout(float(self.timeout_seconds))
            sock.sendall(b"zINSTREAM\0")

            with open(file_path, "rb") as fh:
                while True:
                    chunk = fh.read(self.chunk_size)
                    if not chunk:
                        break
                    sock.sendall(struct.pack("!I", len(chunk)) + chunk)

            sock.sendall(struct.pack("!I", 0))

            chunks: list[bytes] = []
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
                if b"\0" in data or b"\n" in data:
                    break

            raw_reply = b"".join(chunks).rstrip(b"\x00\r\n").decode("utf-8", errors="replace")
        except TimeoutError as exc:
            raise ScannerTechnicalError("ClamAV scan timed out.") from exc
        except OSError as exc:
            raise ScannerTechnicalError(f"ClamAV socket error during scan: {exc}") from exc
        finally:
            sock.close()

        return parse_clamd_reply(raw_reply)


def parse_clamd_reply(reply: str) -> ScanResult:
    """
    Parse a clamd ``INSTREAM`` response strictly.

    Any error, ``INSTREAM size limit exceeded``, or unknown reply raises
    ``ScannerTechnicalError`` and is NEVER treated as clean.
    """
    clean_reply = reply.strip()
    if not clean_reply:
        raise ScannerTechnicalError("Empty response received from ClamAV daemon.")

    if clean_reply.startswith("stream:"):
        payload = clean_reply[len("stream:") :].strip()
    else:
        payload = clean_reply

    if payload == "OK":
        return ScanResult(status="CLEAN")

    if payload.endswith("FOUND"):
        sig = payload[: -len("FOUND")].strip() or "UNKNOWN_MALWARE"
        return ScanResult(status="INFECTED", signature=sig)

    raise ScannerTechnicalError(f"ClamAV scan error: {clean_reply}")
