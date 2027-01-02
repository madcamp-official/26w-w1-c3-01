"""Runs inside the sandbox: every TCP port that starts listening gets a unix socket <dir>/<port>.sock.

The sandbox has its own network namespace, so the host browser reaches app ports only through
these sockets (the host side forwards 127.0.0.1:<port> to them)."""
import os
import socket
import sys
import threading
import time

DIR = sys.argv[1]


def listening():
    ports = {}
    for name, fam in (("/proc/net/tcp", socket.AF_INET), ("/proc/net/tcp6", socket.AF_INET6)):
        try:
            with open(name) as f:
                lines = f.readlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) > 3 and parts[3] == "0A":
                port = int(parts[1].rsplit(":", 1)[1], 16)
                ports.setdefault(port, fam)
    return ports


def pipe(a, b):
    def one(src, dst):
        try:
            while True:
                d = src.recv(65536)
                if not d:
                    break
                dst.sendall(d)
        except OSError:
            pass
        finally:
            for s in (src, dst):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
    t = threading.Thread(target=one, args=(b, a), daemon=True)
    t.start()
    one(a, b)
    t.join(60)
    a.close()
    b.close()


def handle(c, port):
    for host in ("127.0.0.1", "::1"):
        try:
            t = socket.create_connection((host, port), timeout=10)
            t.settimeout(None)
            break
        except OSError:
            t = None
    if t is None:
        c.close()
        return
    pipe(c, t)


def serve(port):
    path = os.path.join(DIR, f"{port}.sock")
    try:
        os.unlink(path)
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path + ".tmp")
    os.chmod(path + ".tmp", 0o600)
    srv.listen(128)
    os.rename(path + ".tmp", path)
    while True:
        c, _ = srv.accept()
        threading.Thread(target=handle, args=(c, port), daemon=True).start()


known = set()
while True:
    for port in listening():
        if port not in known:
            known.add(port)
            threading.Thread(target=serve, args=(port,), daemon=True).start()
    time.sleep(0.3)
