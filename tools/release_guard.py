"""Installed only in the disposable interpreter."""

import os
import sys


def local_only(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
        address = args[0] if event == "socket.getaddrinfo" else args[-1]
        if event != "socket.getaddrinfo":
            if not isinstance(address, tuple):
                return
            address = address[0]
        if address not in ("127.0.0.1", "::1", "localhost", None):
            with open(os.environ["ACME_NETWORK_LOG"], "a") as stream:
                stream.write(event + "\n")
            raise PermissionError("external connection blocked")


sys.addaudithook(local_only)
