"""Apply repository migrations with the application account, after MySQL seeds an empty volume."""
from pathlib import Path

from SmartVoyage.orders.repository import setup as setup_orders
from SmartVoyage.services.events import setup as setup_events
from SmartVoyage.services.storage import transaction


def main():
    sql = Path(__file__).resolve().parents[1] / "sql" / "e02.sql"
    with transaction() as cursor:
        for statement in sql.read_text(encoding="utf-8").split(";"):
            if statement.strip():
                cursor.execute(statement)
    setup_events()
    setup_orders()


if __name__ == "__main__":
    main()
