"""Stream only the SQLite checkpoint volume. Run while the API is stopped."""
import sqlite3
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

DB = Path(__file__).resolve().parents[1] / "runtime" / "workflow.sqlite"


def main():
    mode = sys.argv[1]
    DB.parent.mkdir(parents=True, exist_ok=True)
    if mode == "export":
        if DB.exists():
            # The SQLite backup API includes transactions still in a WAL file.
            with NamedTemporaryFile() as snapshot:
                with sqlite3.connect(DB) as source, sqlite3.connect(snapshot.name) as target:
                    source.backup(target)
                sys.stdout.buffer.write(Path(snapshot.name).read_bytes())
        return
    if mode != "import":
        raise SystemExit("expected export or import")
    if any(path.exists() for path in (DB, DB.with_suffix(".sqlite-wal"), DB.with_suffix(".sqlite-shm"))):
        raise SystemExit("checkpoint volume is not empty")
    payload = sys.stdin.buffer.read()
    if payload:
        temp = DB.with_suffix(".import")
        try:
            temp.write_bytes(payload)
            with sqlite3.connect(temp) as db:
                if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise ValueError("invalid checkpoint database")
            temp.replace(DB)
        finally:
            temp.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
