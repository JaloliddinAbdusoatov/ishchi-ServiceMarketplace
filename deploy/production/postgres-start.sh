#!/bin/sh
set -eu
umask 077
cp /run/secrets/pg_key /tmp/server.key
chmod 600 /tmp/server.key
exec docker-entrypoint.sh postgres -c ssl=on -c ssl_cert_file=/run/secrets/pg_cert -c ssl_key_file=/tmp/server.key -c hba_file=/config/pg_hba.conf -c password_encryption=scram-sha-256 -c statement_timeout=60s -c lock_timeout=10s -c idle_in_transaction_session_timeout=30s
