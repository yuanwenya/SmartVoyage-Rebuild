"""只在本机 R02 数据库初始化 E02。凭据仅存于已忽略的本地配置。"""
import os
import secrets
from pathlib import Path
import mysql.connector
from SmartVoyage.config import Config

root = Path(__file__).resolve().parents[1]
conf = Config()


def secret(name):
    value = os.getenv(name)  # 优先读取进程环境和项目 .env。
    if not value:
        value = secrets.token_hex(32)  # 首次生成，后续启动沿用原值。
        with (root / ".env").open("a", encoding="utf8") as file:
            file.write(f"\n{name}={value}\n")  # 以追加方式保留已有配置。
        os.environ[name] = value  # 当前 Python 进程也立即可用。
    return value


def setup():
    if conf.host not in ("localhost", "127.0.0.1") or conf.port != 3309 or conf.database != "travel_rag":
        raise RuntimeError("请在 R02 本机数据库执行迁移")
    folder = root / "runtime"  # Redis 配置位于忽略目录。
    folder.mkdir(exist_ok=True)
    password = secret("SV_REDIS_PASSWORD")
    if not password.isalnum() or len(password) < 32:
        raise ValueError("SV_REDIS_PASSWORD 需要至少 32 位字母数字")
    (folder / "redis.conf").write_text(
        f"requirepass {password}\nsave \"\"\nappendonly no\n", encoding="utf8")  # 不持久化登录令牌。
    reader = secret("SV_READER_PASSWORD")
    with mysql.connector.connect(host=conf.host, port=conf.port, user="root", database=conf.database,  # 仅初始化阶段使用管理凭据。
                                 password=os.environ["MYSQL_ROOT_PASSWORD"], use_pure=True) as db:
        with db.cursor() as cur:
            for statement in (root / "sql/e02.sql").read_text(encoding="utf8").split(";"):
                if statement.strip():
                    cur.execute(statement)  # 仅执行项目自带的固定 DDL。
            cur.execute("CREATE USER IF NOT EXISTS 'sv_query'@'%' IDENTIFIED BY %s", (reader,))  # 已有账号不重置密码。
            for table in ("weather_data", "flight_tickets", "train_tickets", "concert_tickets"):
                cur.execute(f"GRANT SELECT ON travel_rag.{table} TO 'sv_query'@'%'")  # 不授权用户表。
    with mysql.connector.connect(host=conf.host, port=conf.port, user="sv_query",
                                 password=reader, database=conf.database, use_pure=True) as db:
        with db.cursor() as cur:
            cur.execute("SHOW GRANTS")  # 检查实际授权，防止复用权限过大的账号。
            grants = [row[0] for row in cur.fetchall()]
            if len(grants) != 5 or any(not row.startswith(("GRANT SELECT ON ", "GRANT USAGE ON ")) for row in grants):
                raise RuntimeError("请检查 sv_query 权限")
    print("E02 schema and reader ready")


if __name__ == "__main__":
    setup()
