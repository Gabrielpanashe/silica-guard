"""Start the whole demonstration on this laptop. Nothing leaves it.

    python scripts/run_demo_local.py            # start everything
    python scripts/run_demo_local.py --stop     # stop and remove the container
    python scripts/run_demo_local.py --status   # what is running

Four things, in order: a local PostgreSQL container, the migrations, the API
under uvicorn, and a static server for the dashboard. Windows is the target
platform, so this is Python rather than a shell script and every path is
built with `pathlib`.

**Why local at all.** `ARCHITECTURE.md`: *"all stakeholder demonstrations run
against staging, never production"* — and there is no staging, so the one
Supabase database is both. Demonstrating against it would write demonstration
rows into the live database, and the gateway and model credentials are shared
between environments, so a referral created in the room could text a real
person. A laptop has none of those problems, and no 41-second cold start.

**The database URL this builds always points at 127.0.0.1**, and every script
that writes rows checks that independently through
`scripts/_demo_guard.refuse_unless_local`. Two locks on the same door,
because the cost of being wrong is somebody's health data.

**It does not run Alembic silently.** The target host is printed and
confirmed before a single migration runs, every time, because the habit that
matters is the one that holds when you are in a hurry. `--yes` skips the
prompt and is for `demo_preflight.py`, which has already printed it.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

BACKEND = pathlib.Path(__file__).resolve().parent.parent
REPO = BACKEND.parent

CONTAINER = "silicaguard-demo-db"
PG_PORT = 55432          # deliberately not 5432: never collide with a real local server
PG_USER = "silicaguard"
PG_PASSWORD = "demo-only-not-a-secret"
PG_DB = "silicaguard_demo"
PG_IMAGE = "postgres:16-alpine"

DATABASE_URL = (
    f"postgresql+psycopg://{PG_USER}:{PG_PASSWORD}@127.0.0.1:{PG_PORT}/{PG_DB}"
)
API_PORT = 8000
DASHBOARD_PORT = 8080

#: Identity keys for the demonstration database, and ONLY for it.
#:
#: `services/crypto.py` refuses to work without these and has deliberately no
#: default, because "hashing a national identity number under a guessable key
#: produces a column that looks protected, is not, and cannot be fixed
#: afterwards". The local `.env` sets neither, so the v2 pipeline's identity
#: resolution could not run at all on this laptop.
#:
#: Derived from a fixed string rather than randomly generated, for one
#: practical reason: a fresh random key on every start would make every row
#: encrypted by the previous run unreadable, and the demonstration data is
#: seeded once and used across several runs.
#:
#: These are not secrets and must never reach any other environment. They are
#: here, in a script that refuses every host but localhost, rather than in
#: `.env` -- which points at Supabase and is the file a real key belongs in.
_DEMO_KEY_SEED = b"silicaguard-local-demonstration-only-not-a-secret"


def _demo_identity_keys() -> dict[str, str]:
    import base64
    import hashlib

    hmac_key = base64.urlsafe_b64encode(
        hashlib.sha256(_DEMO_KEY_SEED + b"|hmac").digest()
    ).decode()
    # Fernet wants a 32-byte urlsafe-base64 key, which is the same shape.
    fernet_key = base64.urlsafe_b64encode(
        hashlib.sha256(_DEMO_KEY_SEED + b"|fernet").digest()
    ).decode()
    return {
        "IDENTITY_HMAC_KEY": hmac_key,
        "CONTACT_ENCRYPTION_KEY": fernet_key,
    }


def demo_env(database_url: str) -> dict[str, str]:
    """Everything a demonstration process needs, in one place."""
    env = dict(os.environ)
    env.update(_demo_identity_keys())
    env["DATABASE_URL"] = database_url
    env["AUTO_SEED_ON_BOOT"] = "false"
    env["USSD_V2_ENABLED"] = "true"
    return env


def _run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kwargs)


def _docker() -> str:
    found = shutil.which("docker")
    if not found:
        print(
            "docker not found. Options:\n"
            "  * install Docker Desktop, then re-run; or\n"
            "  * run a PostgreSQL 16 server yourself on 127.0.0.1:"
            f"{PG_PORT} with user {PG_USER!r}, database {PG_DB!r}, and\n"
            "    set DATABASE_URL to the value this script prints; or\n"
            "  * use --sqlite, which needs nothing installed and is enough\n"
            "    for the simulator and the dashboard, but does not exercise\n"
            "    the PostgreSQL migration path.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return found


def _container_state() -> str | None:
    out = _run([_docker(), "ps", "-a", "--filter", f"name=^{CONTAINER}$",
                "--format", "{{.State}}"]).stdout.strip()
    return out or None


def start_database() -> None:
    docker = _docker()
    state = _container_state()
    if state == "running":
        print(f"database  : already running ({CONTAINER})")
        return
    if state:
        print(f"database  : starting existing container {CONTAINER}")
        _run([docker, "start", CONTAINER])
    else:
        print(f"database  : creating {CONTAINER} on 127.0.0.1:{PG_PORT}")
        result = _run([
            docker, "run", "-d", "--name", CONTAINER,
            # Bound to loopback explicitly. Without the 127.0.0.1 prefix
            # Docker publishes on 0.0.0.0 and the demonstration database
            # would be reachable from the conference wifi.
            "-p", f"127.0.0.1:{PG_PORT}:5432",
            "-e", f"POSTGRES_USER={PG_USER}",
            "-e", f"POSTGRES_PASSWORD={PG_PASSWORD}",
            "-e", f"POSTGRES_DB={PG_DB}",
            PG_IMAGE,
        ])
        if result.returncode != 0:
            print(result.stderr, file=sys.stderr)
            raise SystemExit(2)

    for attempt in range(60):
        ready = _run([docker, "exec", CONTAINER, "pg_isready", "-U", PG_USER])
        if ready.returncode == 0:
            print(f"database  : ready after {attempt + 1}s")
            return
        time.sleep(1)
    raise SystemExit("database did not become ready in 60s")


SQLITE_PATH = BACKEND / "demo_local.db"
SQLITE_URL = f"sqlite:///{SQLITE_PATH.as_posix()}"


def build_sqlite(assume_yes: bool) -> str:
    """The no-Docker fallback, and it is a fallback rather than an equal.

    The schema is built with `init_db()` -> `create_all()`, which is exactly
    how the pytest suite builds its database, so it is a well-exercised path.
    What it does **not** do is run the Alembic migrations, so it proves
    nothing about the migration chain -- `create_all()` creates a missing
    table and can never add a missing column, which is the distinction that
    took production down on 2 November.

    For a demonstration that is an acceptable trade: the demonstration shows
    the instrument, the engine and the referral loop, none of which care how
    the tables were created. Use Docker when it is available.
    """
    print()
    print("  SQLITE FALLBACK — no Docker")
    print(f"  file  : {SQLITE_PATH}")
    print("  note  : schema from create_all(), NOT from the migrations.")
    print()
    if not assume_yes:
        answer = input("  type 'yes' to build it here: ").strip()
        if answer != "yes":
            raise SystemExit("not confirmed; nothing was created")

    env = demo_env(SQLITE_URL)
    result = subprocess.run(
        [sys.executable, "-c",
         "import database; database.init_db(); print('schema created')"],
        cwd=BACKEND, env=env,
    )
    if result.returncode != 0:
        raise SystemExit("could not build the SQLite schema")

    # The instrument has to be loaded by hand: migration 0011 is what loads
    # it on the Postgres path, and this path skipped the migrations.
    result = subprocess.run(
        [sys.executable, "-c",
         "import pathlib, yaml, database;"
         "from services import instrument_store;"
         "doc=yaml.safe_load(pathlib.Path('../clinical/instruments/SILICA-ASM-v1.yaml')"
         ".read_text(encoding='utf-8'));"
         "db=database.get_fresh_session();"
         "instrument_store.load(db, doc); db.commit(); db.close();"
         "print('SILICA-ASM v1 loaded')"],
        cwd=BACKEND, env=env,
    )
    if result.returncode != 0:
        print("  warning: the instrument did not load; the simulator will 404",
              file=sys.stderr)
    return SQLITE_URL


def migrate(assume_yes: bool) -> None:
    print()
    print("  ABOUT TO RUN MIGRATIONS")
    print(f"  target host : 127.0.0.1:{PG_PORT}  (local container {CONTAINER})")
    print(f"  database    : {PG_DB}")
    print()
    if not assume_yes:
        answer = input("  type 'yes' to run alembic upgrade head here: ").strip()
        if answer != "yes":
            raise SystemExit("not confirmed; nothing was migrated")

    env = demo_env(DATABASE_URL)
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND, env=env,
    )
    if result.returncode != 0:
        raise SystemExit("migrations failed")
    print("migrations: head")


def _wait_for(url: str, seconds: int = 60) -> bool:
    for _ in range(seconds):
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(1)
    return False


def lan_address() -> str | None:
    """This laptop's address on the local network, for the phone.

    Found by asking the OS which interface it would use to reach the outside
    world, which is the one the phone is on. No packet is sent -- `connect()`
    on a UDP socket only sets the destination.
    """
    import socket

    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("8.8.8.8", 80))
            return probe.getsockname()[0]
        finally:
            probe.close()
    except OSError:
        return None


def start_api(database_url: str = DATABASE_URL, host: str = "0.0.0.0") -> subprocess.Popen:
    env = demo_env(database_url)
    # Bound to every interface, not just loopback, because the demonstration
    # includes the app on a physical handset and a phone cannot reach
    # 127.0.0.1 on somebody else's machine. The database stays on loopback
    # (see start_database), so widening the API does not widen the data.
    print(f"api       : starting uvicorn on http://{host}:{API_PORT}")
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "main:app",
         "--host", host, "--port", str(API_PORT)],
        cwd=BACKEND, env=env,
    )
    if not _wait_for(f"http://127.0.0.1:{API_PORT}/api/health"):
        process.terminate()
        raise SystemExit("the API did not come up")
    print(f"api       : healthy on http://127.0.0.1:{API_PORT}")
    return process


def start_dashboard() -> subprocess.Popen:
    print(f"dashboard : serving {REPO / 'dashboard'} on http://127.0.0.1:{DASHBOARD_PORT}")
    return subprocess.Popen(
        [sys.executable, "-m", "http.server", str(DASHBOARD_PORT), "--bind", "127.0.0.1"],
        cwd=REPO / "dashboard",
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def stop() -> int:
    docker = shutil.which("docker")
    if docker and _container_state():
        _run([docker, "stop", CONTAINER])
        _run([docker, "rm", CONTAINER])
        print(f"removed {CONTAINER}")
    else:
        print("no container to remove")
    print("stop uvicorn and the dashboard server with Ctrl+C in their windows")
    return 0


def status() -> int:
    print(f"container : {_container_state() or 'absent'}")
    for name, url in (("api", f"http://127.0.0.1:{API_PORT}/api/health"),
                      ("dashboard", f"http://127.0.0.1:{DASHBOARD_PORT}/index.html")):
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                print(f"{name:<10}: HTTP {response.status}")
        except Exception as exc:                            # noqa: BLE001
            print(f"{name:<10}: down ({type(exc).__name__})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--yes", action="store_true",
                        help="skip the migration confirmation (for demo_preflight)")
    parser.add_argument("--no-dashboard", action="store_true")
    parser.add_argument("--sqlite", action="store_true",
                        help="no Docker: build a local SQLite file instead. "
                             "Skips the migration chain -- see build_sqlite().")
    args = parser.parse_args(argv)

    if args.stop:
        return stop()
    if args.status:
        return status()

    if args.sqlite:
        database_url = build_sqlite(assume_yes=args.yes)
    else:
        start_database()
        migrate(assume_yes=args.yes)
        database_url = DATABASE_URL
    api = start_api(database_url)
    dashboard = None if args.no_dashboard else start_dashboard()

    lan = lan_address()
    print()
    print("  demonstration environment up")
    print(f"    API            http://127.0.0.1:{API_PORT}")
    if lan:
        print(f"    API (phone)    http://{lan}:{API_PORT}")
    print(f"    API docs       http://127.0.0.1:{API_PORT}/docs")
    print(f"    dashboard      http://127.0.0.1:{DASHBOARD_PORT}/index.html")
    print(f"    simulator      open tools/demo/simulator.html in a browser")
    print()
    keys = _demo_identity_keys()
    print("  the seed, the simulator and the preflight all need these three:")
    print(f"    set DATABASE_URL={database_url}")
    print(f"    set IDENTITY_HMAC_KEY={keys['IDENTITY_HMAC_KEY']}")
    print(f"    set CONTACT_ENCRYPTION_KEY={keys['CONTACT_ENCRYPTION_KEY']}")
    print("    set USSD_V2_ENABLED=true")
    print()
    print("  (local demonstration keys, derived from a fixed string. Not")
    print("   secrets, and never valid anywhere but this laptop.)")
    print()
    print("  next:  python scripts/seed_demo_local.py")
    print("  then:  python scripts/demo_preflight.py")
    print()
    if lan:
        print()
        print("  FOR THE PHONE")
        print(f"    1. Put the phone on the same wifi as this laptop.")
        print(f"    2. Point the app at  http://{lan}:{API_PORT}")
        print( "    3. Windows Firewall will prompt the first time uvicorn")
        print( "       binds a public interface. Allow it on PRIVATE networks")
        print( "       only. If no prompt appeared and the phone cannot")
        print( "       connect, run this once in an elevated PowerShell:")
        print()
        print( '       New-NetFirewallRule -DisplayName "SilicaGuard demo API" `')
        print(f'         -Direction Inbound -LocalPort {API_PORT} -Protocol TCP `')
        print( "         -Action Allow -Profile Private")
        print()
        print( "    4. Check from the phone's browser first: the health URL")
        print(f"       http://{lan}:{API_PORT}/api/health should return JSON.")
        print( "       If that fails it is the network or the firewall, not")
        print( "       the app.")
    print()
    print("  Ctrl+C to stop the API. The container keeps its data; "
          "--stop removes it.")

    try:
        api.wait()
    except KeyboardInterrupt:
        print("\nstopping")
    finally:
        api.terminate()
        if dashboard:
            dashboard.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
