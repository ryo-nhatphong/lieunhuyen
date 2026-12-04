"""Exercise real ASGI requests; importing modules alone cannot validate the server."""
import socket
import threading
import time


def check_http():
    import requests
    import uvicorn
    from backend.main import app
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level='error', lifespan='off'))
    worker = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
    try:
        worker.start()
        deadline = time.monotonic() + 15
        while not server.started and time.monotonic() < deadline:
            time.sleep(.05)
        if not server.started:
            raise RuntimeError('Local HTTP test server failed to start')
        with requests.Session() as session:
            session.trust_env = False
            for route in ('/api/settings', '/api/health'):
                response = session.get(f'http://127.0.0.1:{port}{route}', timeout=15)
                if response.status_code != 200:
                    raise RuntimeError(f'{route}: HTTP {response.status_code}; inspect server traceback')
                if not isinstance(response.json(), dict):
                    raise RuntimeError(f'{route}: unexpected JSON response')
        print('[OK] HTTP /api/settings and /api/health returned 200')
    finally:
        server.should_exit = True
        if worker.is_alive():
            worker.join(20)
        sock.close()


if __name__ == '__main__':
    check_http()
