"""Enable HTTPS on the copied ZipVoice GUI's standard-library HTTP server."""
import base64
import hashlib
import http.server
import importlib.util
import json
import os
from pathlib import Path
import re
import ssl
import stat
import subprocess
import sys
import tempfile
import uuid


def tls_identity(control_dir):
    """Called under the controller lock. The private key stays inside WSL."""
    folder = control_dir / "browser-tls"
    if not folder.exists():
        control_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=control_dir) as staging:
            candidate = Path(staging) / "identity"
            candidate.mkdir(mode=0o700)
            hostname = f"app.{uuid.uuid4().hex}.zipvoice.localhost"
            cert = candidate / "server.pem"
            private = candidate / "private.pem"
            subprocess.run(["/usr/bin/openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
                            "ec_paramgen_curve:P-256", "-nodes", "-days", "3650", "-subj", f"/CN={hostname}",
                            "-addext", f"subjectAltName=DNS:{hostname},IP:127.0.0.1", "-keyout", str(private),
                            "-out", str(cert)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE, check=True, timeout=15)
            private.chmod(0o600)
            pub = subprocess.run(["/usr/bin/openssl", "x509", "-in", str(cert), "-pubkey", "-noout"],
                                 check=True, stdout=subprocess.PIPE, timeout=5).stdout
            der = subprocess.run(["/usr/bin/openssl", "pkey", "-pubin", "-outform", "DER"], input=pub,
                                 check=True, stdout=subprocess.PIPE, timeout=5).stdout
            info = {"hostname": hostname, "spki": base64.b64encode(hashlib.sha256(der).digest()).decode("ascii")}
            (candidate / "identity.json").write_text(json.dumps(info), encoding="ascii")
            candidate.rename(folder)
    for path in (control_dir.parent, control_dir, folder, folder / "private.pem"):
        attributes = path.lstat()
        right_kind = stat.S_ISREG(attributes.st_mode) if path.name == "private.pem" else stat.S_ISDIR(attributes.st_mode)
        if not right_kind or attributes.st_uid != os.getuid() or attributes.st_mode & 0o077:
            raise ValueError("Native HTTPS identity requires private WSL-owned files and directories")
    info = json.loads((folder / "identity.json").read_bytes())
    if (not re.fullmatch(r"app\.[a-f0-9]{32}\.zipvoice\.localhost", info["hostname"])
            or len(base64.b64decode(info["spki"], validate=True)) != 32):
        raise ValueError("Invalid private profile TLS identity")
    return info


def serve(gui_path, identity_dir, hostname, port):
    # Keep the application source and its asset paths intact. Only the server
    # factory referenced by this GUI module is adapted; worker imports are untouched.
    gui_path = Path(gui_path).resolve()
    sys.path.insert(0, str(gui_path.parent))
    spec = importlib.util.spec_from_file_location("zipvoice_gui", gui_path)
    gui = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = gui
    spec.loader.exec_module(gui)
    if gui.http.server.ThreadingHTTPServer is not http.server.ThreadingHTTPServer:
        raise RuntimeError("This native GUI does not expose the supported HTTP server factory")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(identity_dir / "server.pem", identity_dir / "private.pem")

    class SecureServer(http.server.ThreadingHTTPServer):
        def __init__(self, address, handler):
            if address != ("127.0.0.1", port):
                raise ValueError("Unexpected native GUI listener address")
            authority = f"{hostname}:{port}"
            gui.ALLOWED_HOSTS = {authority}
            gui.ALLOWED_ORIGINS = {"https://" + authority}
            super().__init__(address, handler)

        def get_request(self):
            connection, peer = super().get_request()
            try:
                # Handshake in the request thread, without stalling accepts.
                return context.wrap_socket(connection, server_side=True, do_handshake_on_connect=False), peer
            except BaseException:
                connection.close()
                raise

        def process_request_thread(self, connection, peer):
            try:
                connection.settimeout(3.0)
                connection.do_handshake()
            except OSError:
                connection.close()
                return
            connection.settimeout(None)
            super().process_request_thread(connection, peer)

        def shutdown_request(self, connection):
            # Some clients require TLS close_notify, also for responses without
            # a Content-Length. Bound the wait for the peer's close response.
            connection.settimeout(0.5)
            try:
                plain = connection.unwrap()
            except OSError:
                plain = connection
            super().shutdown_request(plain)

    from types import SimpleNamespace
    server_api = SimpleNamespace(**vars(gui.http.server))
    server_api.ThreadingHTTPServer = SecureServer
    gui.http = SimpleNamespace(**vars(gui.http))
    gui.http.server = server_api
    sys.argv = [str(gui_path), "--host", "127.0.0.1", "--port", str(port)]
    return gui.main()


if __name__ == "__main__":
    gui_file, directory, name, service_port = sys.argv[1:]
    raise SystemExit(serve(gui_file, Path(directory), name, int(service_port)))
