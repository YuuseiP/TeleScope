"""Local port checks shared by the launcher and the command line."""

from __future__ import annotations

import socket


def port_in_use(port: int) -> bool:
    """Tell whether a server holds a port on 127.0.0.1, without connecting to it.

    Windows retries refused loopback connections, so probing a closed port burns
    the whole HTTP timeout. Any bind failure counts as "in use", which only means
    the port still gets the real HTTP probe. A server bound to every interface is
    not seen, so this must not be used to pick a free port.
    """

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as candidate:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:
            candidate.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        try:
            candidate.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False
