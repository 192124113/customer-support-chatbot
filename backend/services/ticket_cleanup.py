"""Removal of old support tickets together with their call notifications and call logs.

Works from the SQLAlchemy metadata, so it follows foreign keys automatically (and, for tables
that store a plain `ticket_id` / `notification_id` / `call_id` column without a declared
foreign key, it matches those by name). Everything runs in ONE transaction: either the whole
ticket disappears or nothing does.
"""
import logging
from datetime import timedelta

from sqlalchemy import delete, inspect, select

from backend.database import crud, models
from backend.timeutil import utcnow

logger = logging.getLogger("support-bot.cleanup")

_FINAL_STATUSES = {"RESOLVED", "CLOSED"}


def is_final(ticket) -> bool:
    """True when the ticket is finished (resolved/closed)."""
    status = str(getattr(ticket, "status", "") or "").upper()
    return getattr(ticket, "resolved_at", None) is not None or status in _FINAL_STATUSES


def _pk_column(table):
    return list(table.primary_key.columns)[0]


def _notification_table():
    model = getattr(models, "CallNotification", None)
    return model.__table__ if model is not None else None


def _links(parent, child):
    """Columns of `child` that point at rows of `parent`: (child_column, parent_column)."""
    found = {}
    for fk in child.foreign_keys:
        if fk.column.table is parent:
            found[fk.parent.name] = (fk.parent, fk.column)
    names = []
    if parent is models.SupportTicket.__table__:
        names = ["ticket_id"]
    elif parent is _notification_table():
        names = ["notification_id", "call_id"]
    for name in names:
        if name in child.c and name not in found:
            found[name] = (child.c[name], _pk_column(parent))
    return list(found.values())


def _purge(db, table, condition, counts):
    """Delete rows of `table` matching `condition`, children first."""
    for child in table.metadata.sorted_tables:
        if child is table:
            continue
        for child_col, parent_col in _links(table, child):
            sub = select(parent_col).where(condition)
            _purge(db, child, child_col.in_(sub), counts)
    result = db.execute(delete(table).where(condition))
    counts[table.name] = counts.get(table.name, 0) + (result.rowcount or 0)


def delete_ticket(db, ticket) -> dict:
    """Delete one ticket and everything attached to it. Returns {table_name: rows_deleted}."""
    table = models.SupportTicket.__table__
    pk_value = inspect(ticket).identity[0]
    counts: dict = {}
    try:
        _purge(db, table, _pk_column(table) == pk_value, counts)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Ticket delete failed; nothing was removed")
        raise
    return counts


def purge_old(db, older_than_days: int, include_open: bool = False) -> dict:
    """Delete finished tickets older than N days (age = resolved date, else created date).
    include_open=True also deletes unresolved ones (use for old test data)."""
    cutoff = utcnow() - timedelta(days=older_than_days)
    victims = []
    for t in crud.list_all_tickets(db, None, None):
        if not include_open and not is_final(t):
            continue
        stamp = getattr(t, "resolved_at", None) or getattr(t, "created_at", None)
        if stamp is not None and stamp < cutoff:
            victims.append(t)
    ids = []
    for t in victims:
        tid = getattr(t, "id", None)
        delete_ticket(db, t)
        ids.append(tid)
    return {"deleted": len(ids), "ticket_ids": ids}
