import os

from .server import make_server

if __name__ == "__main__":
    server = make_server(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8080")))
    print(f"leadflow webhook server on http://{server.server_address[0]}:{server.server_address[1]}")
    server.serve_forever()
