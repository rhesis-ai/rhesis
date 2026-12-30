"""Docker's health check: the image has no curl."""

import os
import socket
import sys


def main() -> None:
    if path := os.environ.get("CODE_RUNNER_SOCKET"):
        connection = socket.socket(socket.AF_UNIX)
        connection.connect(path)
    else:
        connection = socket.create_connection(("127.0.0.1", 8080))
    with connection:
        connection.settimeout(4)
        connection.sendall(b"GET /health HTTP/1.0\r\n\r\n")
        sys.exit(0 if b" 200 " in connection.recv(64) else 1)


if __name__ == "__main__":
    main()
