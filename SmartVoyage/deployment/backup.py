"""Offline logical backup and fresh-project restore for the E12 Compose stack."""
import argparse
import json
import os
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[2]
WRITERS = ("api", "worker", "refund", "order-mcp")
FILES = ("mysql.sql", "workflow.sqlite")
SEED = {"weather_data", "flight_tickets", "train_tickets", "concert_tickets"}
MYSQL = 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -u root travel_rag'
DUMP = ('MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqldump -u root --single-transaction '
        '--no-tablespaces --set-gtid-purged=OFF travel_rag')
REQUEUE = ("UPDATE sv_order_outbox e LEFT JOIN sv_order_consumed c ON c.event_id=e.id "
           "SET e.published_at=NULL WHERE c.event_id IS NULL;")


class Stack:
    def __init__(self, project, env_file):
        self.project = project
        self.command = ["docker", "compose", "-p", project, "--env-file", str(env_file),
                        "-f", "compose.e12.yml"]

    def run(self, *args, capture=False, payload=None):
        return subprocess.run(
            [*self.command, *args], cwd=ROOT, check=True, input=payload,
            stdout=subprocess.PIPE if capture else None,
        ).stdout

    def mysql(self, command, payload=None):
        return self.run("exec", "-T", "mysql", "sh", "-ec", command, capture=True, payload=payload)

    def checkpoint(self, mode, payload=None):
        return self.run("run", "--rm", "--no-deps", "-T", "api", "python", "-m",
                        "SmartVoyage.deployment.checkpoints", mode, capture=True, payload=payload)


def backup(stack, archive):
    if archive.exists():
        raise ValueError("choose a new backup path")
    archive.parent.mkdir(parents=True, exist_ok=True)
    running = set(stack.run("ps", "--services", "--status", "running", capture=True).decode().splitlines())
    writers = sorted(running.intersection(WRITERS))
    if "mysql" not in running:
        raise ValueError("start the source MySQL service first")
    try:
        if writers:
            stack.run("stop", *writers)
        sql = stack.mysql(DUMP)
        if b"CREATE TABLE" not in sql:
            raise ValueError("MySQL dump is incomplete")
        sqlite = stack.checkpoint("export")
        with NamedTemporaryFile(dir=archive.parent, delete=False) as temp:
            staged = Path(temp.name)
        try:
            with ZipFile(staged, "w", compression=ZIP_DEFLATED) as target:
                target.writestr("manifest.json", json.dumps({"schema": 1, "project": stack.project}))
                for name, data in zip(FILES, (sql, sqlite), strict=True):
                    target.writestr(name, data)
            staged.replace(archive)
        finally:
            staged.unlink(missing_ok=True)
    finally:
        if writers:
            stack.run("start", *writers)


def restore(stack, archive):
    # SQL is executable: only restore archives created from a trusted SmartVoyage instance.
    with ZipFile(archive) as source:
        if sorted(source.namelist()) != sorted((*FILES, "manifest.json")):
            raise ValueError("unexpected backup members")
        manifest = json.loads(source.read("manifest.json"))
        if manifest["schema"] != 1 or manifest["project"] == stack.project:
            raise ValueError("restore requires a different, empty Compose project")
        sql, sqlite = (source.read(name) for name in FILES)
    if b"CREATE TABLE" not in sql or (sqlite and not sqlite.startswith(b"SQLite format 3\0")):
        raise ValueError("backup payload is invalid")
    # Include stopped containers and detached volumes, so retries never overwrite a partially restored project.
    volumes = subprocess.check_output([
        "docker", "volume", "ls", "-q", "--filter", f"label=com.docker.compose.project={stack.project}"
    ]).strip()
    if volumes or stack.run("ps", "-aq", capture=True).strip():
        raise ValueError("restore target has existing volumes or containers")
    stack.run("up", "-d", "--wait", "mysql")
    tables = stack.mysql(MYSQL + ' -Nse "SHOW TABLES"').decode().splitlines()
    if set(tables) != SEED:
        raise ValueError("restore target schema is not a fresh seed database")
    stack.checkpoint("import", sqlite)
    stack.mysql(MYSQL, sql)
    # The fresh broker has no backlog. Re-publish only outbox events without a receipt.
    stack.mysql(MYSQL, REQUEUE.encode("utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["backup", "restore"])
    parser.add_argument("--project", required=True)
    parser.add_argument("--env-file", type=Path, default=ROOT / "SmartVoyage" / ".env")
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    env_file = args.env_file.resolve()
    os.environ["SV_DEPLOY_ENV_FILE"] = str(env_file)
    stack = Stack(args.project, env_file)
    action = backup if args.action == "backup" else restore
    action(stack, args.archive.resolve())


if __name__ == "__main__":
    main()
