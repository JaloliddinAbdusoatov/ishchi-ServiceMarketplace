"""Run only inside the approved rehearsal backend. No target arguments."""
import os
import socket
import ssl
import sys
import urllib.error
import urllib.request
import struct

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.production")
django.setup()
from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from redis.exceptions import ConnectionError as RedisConnectionError, OutOfMemoryError
from apps.common.production_authorization import DEPLOYMENT

if DEPLOYMENT != "ishchi-rehearsal-v3/rehearsal-v3.invalid" or settings.PRODUCTION_PURPOSE != "runtime":
    raise SystemExit("Wrong rehearsal deployment or purpose")


def runtime():
    with connection.cursor() as c:
        c.execute("SELECT current_database(),current_user,session_user,ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()")
        assert c.fetchone() == ("ishchi_marketplace_rehearsal_v3", "ishchi_rh3_app", "ishchi_rh3_app", True)
        c.execute("SELECT has_schema_privilege(current_user,'public','CREATE'),pg_has_role(current_user,'ishchi_rh3_owner','MEMBER')")
        assert c.fetchone() == (False, False)
    executor = MigrationExecutor(connection)
    nodes = set(executor.loader.graph.nodes)
    assert len(nodes) == 56 and set(executor.loader.applied_migrations) == nodes
    assert not executor.migration_plan(executor.loader.graph.leaf_nodes())
    cache.set("rehearsal-probe", 17, timeout=10)
    assert cache.get("rehearsal-probe") == 17
    cache.delete("rehearsal-probe")
    with cache.lock("rehearsal-lock", timeout=8, blocking_timeout=1):
        assert not cache.lock("rehearsal-lock", timeout=8).acquire(blocking=False)
    # Use the intended socket for both negative TLS handshakes.
    for endpoint, port, cafile in (("redis-rehearsal-v3", 6379, "/run/secrets/redis-ca.pem"),
                                   ("postgres-rehearsal-v3", 5432, "/run/secrets/postgres-ca.pem")):
        for ca, hostname in ((None, endpoint), (cafile, "wrong.invalid")):
            context = ssl.create_default_context(cafile=ca)
            with socket.create_connection((endpoint, port), timeout=3) as sock:
                if port == 5432:
                    sock.sendall(struct.pack("!II", 8, 80877103))
                    assert sock.recv(1) == b"S"
                try:
                    with context.wrap_socket(sock, server_hostname=hostname):
                        raise AssertionError("TLS identity unexpectedly accepted")
                except ssl.SSLCertVerificationError:
                    pass


def exhaustion():
    # Use only on a synthetic, quiescent instance. Values are incompressible, TTL-bounded.
    sentinel = "oom-sentinel"
    cache.set(sentinel, 1, timeout=300)
    written = []
    try:
        for i in range(320):
            key = f"oom-fixture-{i}"
            try:
                cache.set(key, os.urandom(1024 * 1024), timeout=300)
            except OutOfMemoryError:
                assert cache.get(sentinel) == 1
                return
            written.append(key)
        raise AssertionError("No Redis OOM at the bounded write budget")
    finally:
        for key in written:
            cache.delete(key)
        cache.delete(sentinel)


if __name__ == "__main__":
    action, = sys.argv[1:]
    if action == "runtime":
        runtime()
    elif action == "oom":
        exhaustion()
    elif action == "outage":
        try:
            cache.get("outage-probe")
        except RedisConnectionError:
            pass
        else:
            raise AssertionError("Redis outage did not propagate")
        request = urllib.request.Request("http://127.0.0.1:8000/api/v1/health/ready/",
                                         headers={"Host": "rehearsal-v3.invalid", "X-Forwarded-Proto": "https"})
        try:
            urllib.request.urlopen(request, timeout=12)
        except urllib.error.HTTPError as error:
            assert error.code == 503
        else:
            raise AssertionError("Gateway dependency readiness stayed open")
    else:
        raise SystemExit("Unknown probe")
    print("PASS", action)
