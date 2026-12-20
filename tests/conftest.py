"""Real loopback fixture. Browser tests opt into the numeric loopback allowlist."""

import socket
from threading import Event, Thread

import pytest


@pytest.fixture
def web_service(tmp_path):
    from acme.application.bootstrap import Settings
    from acme.application.service import compose

    return compose(Settings(workspace=tmp_path / "workspace"))


@pytest.fixture
def local_site(web_service):
    import uvicorn

    from acme.entrypoints.web import create_app

    ready = Event()

    class Server(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets)
            ready.set()

    server = Server(
        uvicorn.Config(
            create_app(web_service),
            host="127.0.0.1",
            access_log=False,
            log_config=None,
            ws="none",
        )
    )
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        thread = Thread(target=server.run, kwargs={"sockets": [listener]})
        try:
            thread.start()
            assert ready.wait(10) and server.started
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            if thread.ident is not None:
                thread.join(10)
                assert not thread.is_alive()
