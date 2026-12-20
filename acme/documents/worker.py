"""Short-lived local parser with no inherited settings or network."""

import resource
import sys


def offline(event, args):
    if event.startswith("socket."):
        raise PermissionError


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    sys.addaudithook(offline)
    from acme.documents.readers import FILE_LIMIT, decode

    parsed = decode(sys.stdin.buffer.read(FILE_LIMIT + 1), sys.argv[1])
    output = parsed.model_dump_json().encode()
    if len(output) > 48 << 20:
        raise ValueError
    sys.stdout.buffer.write(output)
