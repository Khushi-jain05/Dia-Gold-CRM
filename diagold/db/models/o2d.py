"""What the O2D Google Sheet already holds from the CRM (2 Dec 2026).

The client's order-to-delivery tracker (Google Sheet "O2D FMS") is fed from
the CRM - one row per job on the main tab, and one "Done" line per step on the
Form tab (the lines the doers' phone app used to add). This remembers what
was written so a sync sends only what changed, never the same line twice.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from diagold.db.models.base import Base, PKMixin


class O2DSync(Base, PKMixin):
    __tablename__ = "o2d_sync"
    __table_args__ = (UniqueConstraint("kind", "key", name="uq_o2d_sync"),)

    # "row"  - key = job no; sheet_row = its row on the main tab
    # "form" - key = "<job no>:<step>"; a Done line added to the Form tab
    kind: Mapped[str] = mapped_column(String(8))
    key: Mapped[str] = mapped_column(String(64))
    sheet_row: Mapped[int | None] = mapped_column(nullable=True)
    # The CRM added the row itself (a job the sheet did not have). A row the
    # sheet already had keeps its own order columns - only the steps are filled.
    created: Mapped[bool] = mapped_column(Boolean, default=False)
    value_hash: Mapped[str] = mapped_column(String(64), default="")
    sent_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
