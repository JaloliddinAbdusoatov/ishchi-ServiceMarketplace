"""Isolated synthetic PKI, strict X.509 verification, and Python 3.14 / redis-py TLS compatibility tests."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import threading

import pytest

DEPLOY_DIR = Path(__file__).resolve().parent
REHEARSAL_DIR = DEPLOY_DIR / "rehearsal"
REPO_ROOT = DEPLOY_DIR.parent
for path in (str(DEPLOY_DIR), str(REHEARSAL_DIR), str(REPO_ROOT / "backend")):
    if path not in sys.path:
        sys.path.insert(0, path)

import fixtures  # noqa: E402
import release_inputs  # noqa: E402
from redis.connection import SSLConnection  # noqa: E402

OPENSSL = fixtures.resolve_openssl()


def _make_old_ca_chain(secrets_dir: Path, auth_dir: Path, *, group="redis", ca_name="redis-ca.pem",
                       stem="redis", host="redis-rehearsal-v3"):
    """Reproduce the defective pre-B.1 CA profile (CA:TRUE without keyUsage)."""
    cakey = auth_dir / f"{group}-old-ca.key"
    ca_path = secrets_dir / ca_name
    key_path, crt_path = fixtures.leaf_paths(secrets_dir, stem)
    fixtures.checked(
        OPENSSL, "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-days", "2",
        "-subj", f"/CN=ISHCHI old {group}", "-addext", "basicConstraints=critical,CA:TRUE",
        "-keyout", str(cakey), "-out", str(ca_path),
    )
    csr = auth_dir / f"{stem}-old.csr"
    ext = auth_dir / f"{stem}-old.ext"
    ext.write_text(f"basicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:{host}\n", encoding="ascii")
    fixtures.checked(OPENSSL, "req", "-newkey", "rsa:2048", "-nodes", "-subj", f"/CN={host}", "-keyout", str(key_path), "-out", str(csr))
    fixtures.checked(OPENSSL, "x509", "-req", "-in", str(csr), "-CA", str(ca_path), "-CAkey", str(cakey),
                     "-set_serial", "9988776655", "-days", "1", "-extfile", str(ext), "-out", str(crt_path))
    return ca_path, crt_path, key_path


def _setup_valid_pki(tmp_path: Path):
    secrets_dir = tmp_path / "secrets"
    auth_dir = tmp_path / "authority"
    secrets_dir.mkdir()
    auth_dir.mkdir()
    verified = fixtures.generate_pki(OPENSSL, secrets_dir, auth_dir)
    return secrets_dir, auth_dir, verified


def _run_tls_echo_once(certfile: Path, keyfile: Path):
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    server_ctx.load_cert_chain(certfile=str(certfile), keyfile=str(keyfile))
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    srv.settimeout(5)
    port = srv.getsockname()[1]
    errors = []

    def serve():
        try:
            conn, _ = srv.accept()
            with conn:
                try:
                    with server_ctx.wrap_socket(conn, server_side=True) as tls_conn:
                        data = tls_conn.recv(64)
                        if data:
                            tls_conn.sendall(b"+PONG\r\n")
                except ssl.SSLError as exc:
                    errors.append(exc)
        finally:
            srv.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return port, thread, errors


def test_corrected_pki_profile_generates_and_verifies_all_six_chains(tmp_path):
    secrets_dir, _, verified = _setup_valid_pki(tmp_path)
    assert len(verified) == 6
    expected_hosts = {
        "postgres-rehearsal-v3", "redis-rehearsal-v3", "rehearsal-v3.invalid",
        "postgres-suite-v3", "redis-suite-v3", "postgres-restore-v3",
    }
    assert {entry[1] for entry in verified} == expected_hosts
    for group, host, ca_path, crt_path, key_path in fixtures.iter_pki_chains(secrets_dir):
        result = subprocess.run(
            [OPENSSL, "verify", "-x509_strict", "-purpose", "sslserver",
             "-verify_hostname", host, "-CAfile", str(ca_path), str(crt_path)],
            capture_output=True, text=True, check=False,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip().endswith(": OK")
        ca_text = fixtures.checked(OPENSSL, "x509", "-in", str(ca_path), "-text", "-noout").decode()
        assert "X509v3 Basic Constraints: critical" in ca_text and "CA:TRUE" in ca_text
        assert "X509v3 Key Usage: critical" in ca_text and "Certificate Sign" in ca_text and "CRL Sign" in ca_text
        assert "X509v3 Subject Key Identifier:" in ca_text and "X509v3 Authority Key Identifier:" in ca_text
        leaf_text = fixtures.checked(OPENSSL, "x509", "-in", str(crt_path), "-text", "-noout").decode()
        assert "X509v3 Basic Constraints: critical" in leaf_text and "CA:FALSE" in leaf_text
        assert "X509v3 Key Usage: critical" in leaf_text and "Digital Signature" in leaf_text and "Key Encipherment" in leaf_text
        assert "TLS Web Server Authentication" in leaf_text
        assert "X509v3 Subject Key Identifier:" in leaf_text and "X509v3 Authority Key Identifier:" in leaf_text
        assert f"DNS:{host}" in leaf_text
        assert fixtures.checked(OPENSSL, "x509", "-in", str(crt_path), "-pubkey", "-noout") == fixtures.checked(
            OPENSSL, "pkey", "-in", str(key_path), "-pubout"
        )


def test_old_ca_profile_without_key_usage_is_rejected(tmp_path):
    secrets_dir, auth_dir, _ = _setup_valid_pki(tmp_path)
    ca_path, crt_path, _ = _make_old_ca_chain(secrets_dir, auth_dir)
    result = subprocess.run(
        [OPENSSL, "verify", "-x509_strict", "-purpose", "sslserver",
         "-verify_hostname", "redis-rehearsal-v3", "-CAfile", str(ca_path), str(crt_path)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    assert "error 92" in (result.stdout + result.stderr).lower() or "key usage" in (result.stdout + result.stderr).lower()
    with pytest.raises(ValueError):
        fixtures.verify_pki_chains(OPENSSL, secrets_dir)


def test_wrong_hostname_is_rejected(tmp_path):
    secrets_dir, _, _ = _setup_valid_pki(tmp_path)
    ca_path = secrets_dir / "redis-ca.pem"
    crt_path = secrets_dir / "redis.crt"
    for bad_host in ("wrong.invalid", "redis-rehearsal", "redis-production"):
        result = subprocess.run(
            [OPENSSL, "verify", "-x509_strict", "-purpose", "sslserver",
             "-verify_hostname", bad_host, "-CAfile", str(ca_path), str(crt_path)],
            capture_output=True, text=True, check=False,
        )
        assert result.returncode != 0
    # Swapping main pg cert with redis cert fails strict chain verification.
    (secrets_dir / "redis.crt").write_bytes((secrets_dir / "postgres.crt").read_bytes())
    (secrets_dir / "redis.key").write_bytes((secrets_dir / "postgres.key").read_bytes())
    with pytest.raises(ValueError):
        fixtures.verify_pki_chains(OPENSSL, secrets_dir)


def test_wrong_ca_is_rejected(tmp_path):
    secrets_dir, _, _ = _setup_valid_pki(tmp_path)
    result = subprocess.run(
        [OPENSSL, "verify", "-x509_strict", "-purpose", "sslserver",
         "-verify_hostname", "redis-rehearsal-v3",
         "-CAfile", str(secrets_dir / "postgres-ca.pem"), str(secrets_dir / "redis.crt")],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    (secrets_dir / "redis-ca.pem").write_bytes((secrets_dir / "postgres-ca.pem").read_bytes())
    with pytest.raises(ValueError):
        fixtures.verify_pki_chains(OPENSSL, secrets_dir)


def test_expired_certificate_is_rejected(tmp_path):
    secrets_dir, auth_dir, _ = _setup_valid_pki(tmp_path)
    csr = auth_dir / "redis-expired.csr"
    key_path = secrets_dir / "redis.key"
    crt_path = secrets_dir / "redis.crt"
    ext = auth_dir / "redis.ext"
    fixtures.checked(OPENSSL, "req", "-new", "-key", str(key_path), "-subj", "/CN=redis-rehearsal-v3", "-out", str(csr))
    fixtures.checked(
        OPENSSL, "x509", "-req", "-sha256", "-in", str(csr),
        "-CA", str(secrets_dir / "redis-ca.pem"), "-CAkey", str(auth_dir / "redis-ca.key"),
        "-set_serial", "1122334455",
        "-not_before", "20200101000000Z", "-not_after", "20200102000000Z",
        "-extfile", str(ext), "-out", str(crt_path),
    )
    with pytest.raises(ValueError):
        fixtures.verify_pki_chains(OPENSSL, secrets_dir)


def test_invalid_certificate_purpose_is_rejected(tmp_path):
    secrets_dir, auth_dir, _ = _setup_valid_pki(tmp_path)
    csr = auth_dir / "redis-clientauth.csr"
    ext = auth_dir / "redis-clientauth.ext"
    ext.write_text(
        "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
        "extendedKeyUsage=clientAuth\nsubjectAltName=DNS:redis-rehearsal-v3\n",
        encoding="ascii",
    )
    fixtures.checked(OPENSSL, "req", "-new", "-key", str(secrets_dir / "redis.key"),
                     "-subj", "/CN=redis-rehearsal-v3", "-out", str(csr))
    fixtures.checked(
        OPENSSL, "x509", "-req", "-sha256", "-in", str(csr),
        "-CA", str(secrets_dir / "redis-ca.pem"), "-CAkey", str(auth_dir / "redis-ca.key"),
        "-set_serial", "5544332211", "-days", "1", "-extfile", str(ext), "-out", str(secrets_dir / "redis.crt"),
    )
    with pytest.raises(ValueError):
        fixtures.verify_pki_chains(OPENSSL, secrets_dir)


@pytest.mark.parametrize("bad_bc", ["basicConstraints=critical,CA:FALSE", "basicConstraints=CA:TRUE"])
def test_invalid_ca_basic_constraints_are_rejected(tmp_path, bad_bc):
    secrets_dir, auth_dir, _ = _setup_valid_pki(tmp_path)
    ca_path = secrets_dir / "redis-ca.pem"
    cakey = auth_dir / "redis-ca.key"
    fixtures.checked(
        OPENSSL, "req", "-x509", "-new", "-key", str(cakey), "-sha256", "-days", "2",
        "-subj", "/CN=ISHCHI bad bc CA",
        "-addext", bad_bc, "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        "-out", str(ca_path),
    )
    fixtures.checked(
        OPENSSL, "x509", "-req", "-sha256", "-in", str(auth_dir / "redis.csr"),
        "-CA", str(ca_path), "-CAkey", str(cakey), "-set_serial", "777777",
        "-days", "1", "-extfile", str(auth_dir / "redis.ext"), "-out", str(secrets_dir / "redis.crt"),
    )
    with pytest.raises(ValueError):
        fixtures.verify_pki_chains(OPENSSL, secrets_dir)


@pytest.mark.parametrize("bad_ku", [
    "keyUsage=critical,digitalSignature",
    "keyUsage=critical,keyCertSign",
    "keyUsage=keyCertSign,cRLSign",
])
def test_invalid_ca_key_usage_are_rejected(tmp_path, bad_ku):
    secrets_dir, auth_dir, _ = _setup_valid_pki(tmp_path)
    ca_path = secrets_dir / "redis-ca.pem"
    cakey = auth_dir / "redis-ca.key"
    fixtures.checked(
        OPENSSL, "req", "-x509", "-new", "-key", str(cakey), "-sha256", "-days", "2",
        "-subj", "/CN=ISHCHI bad ku CA",
        "-addext", "basicConstraints=critical,CA:TRUE", "-addext", bad_ku,
        "-out", str(ca_path),
    )
    fixtures.checked(
        OPENSSL, "x509", "-req", "-sha256", "-in", str(auth_dir / "redis.csr"),
        "-CA", str(ca_path), "-CAkey", str(cakey), "-set_serial", "888888",
        "-days", "1", "-extfile", str(auth_dir / "redis.ext"), "-out", str(secrets_dir / "redis.crt"),
    )
    with pytest.raises(ValueError):
        fixtures.verify_pki_chains(OPENSSL, secrets_dir)


@pytest.mark.parametrize("corrupt_name", ["redis.crt", "redis-ca.pem", "suite_ca", "restore_cert"])
def test_malformed_certificates_are_rejected(tmp_path, corrupt_name):
    secrets_dir, _, _ = _setup_valid_pki(tmp_path)
    (secrets_dir / corrupt_name).write_text("-----BEGIN CERTIFICATE-----\nNOT_VALID_PEM\n-----END CERTIFICATE-----\n", encoding="ascii")
    with pytest.raises(ValueError):
        fixtures.verify_pki_chains(OPENSSL, secrets_dir)


@pytest.mark.parametrize("missing_name", ["postgres-ca.pem", "redis.crt", "tls.key", "suite_pg_cert", "suite_redis_key", "restore_ca"])
def test_missing_required_certificate_files_fail_closed(tmp_path, missing_name, monkeypatch):
    secrets_dir, _, _ = _setup_valid_pki(tmp_path)
    (secrets_dir / missing_name).unlink()
    with pytest.raises(ValueError):
        fixtures.verify_pki_chains(OPENSSL, secrets_dir)
    monkeypatch.setattr(fixtures, "ROOT", secrets_dir)
    with pytest.raises(ValueError):
        fixtures.issue(OPENSSL, "runtime", datetime.now(timezone.utc) + timedelta(minutes=10))


def test_isolated_localhost_python_tls_fixture_matches_redis_py_ssl_behavior(tmp_path):
    secrets_dir, auth_dir, _ = _setup_valid_pki(tmp_path)
    redis_crt = secrets_dir / "redis.crt"
    redis_key = secrets_dir / "redis.key"
    redis_ca = secrets_dir / "redis-ca.pem"
    postgres_ca = secrets_dir / "postgres-ca.pem"

    # 1. Valid corrected profile succeeds with redis-py SSLConnection verification behavior.
    port, thread, _ = _run_tls_echo_once(redis_crt, redis_key)
    conn = SSLConnection(
        host="redis-rehearsal-v3", port=port,
        ssl_cert_reqs="required", ssl_check_hostname=True, ssl_ca_certs=str(redis_ca),
    )
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        with conn._wrap_socket_with_ssl(raw) as tls_sock:
            assert tls_sock.version() in ("TLSv1.2", "TLSv1.3")
            tls_sock.sendall(b"PING\r\n")
            assert tls_sock.recv(32) == b"+PONG\r\n"
    thread.join(timeout=2)

    # 2. Wrong hostname fails closed.
    port, thread, _ = _run_tls_echo_once(redis_crt, redis_key)
    wrong_host_conn = SSLConnection(
        host="wrong.invalid", port=port,
        ssl_cert_reqs="required", ssl_check_hostname=True, ssl_ca_certs=str(redis_ca),
    )
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        with pytest.raises(ssl.SSLCertVerificationError):
            wrong_host_conn._wrap_socket_with_ssl(raw)
    thread.join(timeout=2)

    # 3. Wrong CA fails closed.
    port, thread, _ = _run_tls_echo_once(redis_crt, redis_key)
    wrong_ca_conn = SSLConnection(
        host="redis-rehearsal-v3", port=port,
        ssl_cert_reqs="required", ssl_check_hostname=True, ssl_ca_certs=str(postgres_ca),
    )
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        with pytest.raises(ssl.SSLCertVerificationError):
            wrong_ca_conn._wrap_socket_with_ssl(raw)
    thread.join(timeout=2)

    # 4. Old CA profile without keyUsage fails with the exact observed Python error.
    old_ca, old_crt, old_key = _make_old_ca_chain(secrets_dir, auth_dir)
    port, thread, _ = _run_tls_echo_once(old_crt, old_key)
    old_conn = SSLConnection(
        host="redis-rehearsal-v3", port=port,
        ssl_cert_reqs="required", ssl_check_hostname=True, ssl_ca_certs=str(old_ca),
    )
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        with pytest.raises(ssl.SSLCertVerificationError, match="key usage"):
            old_conn._wrap_socket_with_ssl(raw)
    thread.join(timeout=2)


def test_release_inputs_enforces_strict_pki_before_preflight_pass(tmp_path, monkeypatch):
    secrets_dir, _, _ = _setup_valid_pki(tmp_path)
    trust_dir = tmp_path / "trust"
    trust_dir.mkdir()
    img = "sha256:" + "a" * 64
    (secrets_dir / "release.env").write_text(
        f"BACKEND_IMAGE={img}\nFRONTEND_IMAGE={img}\nSUITE_IMAGE={img}\n", encoding="ascii"
    )
    (trust_dir / "release").write_text(f"{img}|{img}\n", encoding="ascii")

    monkeypatch.setattr(release_inputs, "SECRETS_ROOT", secrets_dir)
    monkeypatch.setattr(release_inputs, "TRUST_ROOT", trust_dir)

    def fake_check_output(cmd, **kwargs):
        if "image" in cmd:
            return img + "\n"
        return "npipe:////./pipe/dockerDesktopLinuxEngine\n"

    monkeypatch.setattr(release_inputs.subprocess, "check_output", fake_check_output)
    assert release_inputs.release_inputs(OPENSSL) == secrets_dir / "release.env"

    (secrets_dir / "restore_cert").unlink()
    with pytest.raises(ValueError):
        release_inputs.release_inputs(OPENSSL)
