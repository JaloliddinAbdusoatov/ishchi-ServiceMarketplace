"""Operator-only, single disposable suite per process. Never consume ambient target variables."""
import os
from pathlib import Path
import sys
from urllib.parse import quote

if __name__ == "__main__":
    kind, = sys.argv[1:]
    secrets = Path("/run/secrets")
    env = {"PATH": os.environ["PATH"], "HOME": "/tmp", "PYTHON_DOTENV_DISABLED": "1",
           "PYTHONDONTWRITEBYTECODE": "1", "ISHCHI_ENV": "test"}
    if kind == "pg":
        suite, settings = "pgtests", "postgres_integration"
        env.update(DB_HOST="postgres-suite-v3", DB_NAME="ishchi_marketplace_sprint1_rehearsal_v3",
                   DB_USER="ishchi_rh3_suite", DB_PORT="5432", DB_SSLMODE="verify-full",
                   DB_PASSWORD=(secrets / "suite_password").read_text().strip(),
                   DB_SSLROOTCERT="/run/secrets/suite_ca", DB_AUTHORIZATION_FILE="/run/secrets/suite_ticket")
    elif kind == "redis":
        suite, settings = "redistests", "testing"
        password = quote((secrets / "suite_password").read_text().strip(), safe="")
        env.update(REDIS_URL=f"rediss://ishchi_rh3_suite:{password}@redis-suite-v3:6379/0",
                   REDIS_SSLROOTCERT="/run/secrets/suite_ca", REDIS_AUTHORIZATION_FILE="/run/secrets/suite_ticket")
    else:
        raise SystemExit("Select pg or redis")
    args = [sys.executable, "-m", "pytest", suite, "--ds=config.settings." + settings, "-q",
            "-o", "cache_dir=/tmp/pytest-cache", "--tb=short"]
    os.execve(sys.executable, args, env)
