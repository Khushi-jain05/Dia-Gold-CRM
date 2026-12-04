"""Authentication and permission helpers."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from diagold.db.models import User
from diagold.services.rights import RightsSet, load_rights, master_for_menu_key


@dataclass
class CurrentUser:
    """Lightweight session object held by the running app after login."""

    id: int
    username: str
    full_name: str
    is_superuser: bool
    role_name: str | None
    rights: RightsSet = field(default_factory=RightsSet)

    # -- per-master authorisation ---------------------------------------
    def master_for(self, menu_key: str) -> str | None:
        """The rights master a screen belongs to, if it is governed by one."""
        return master_for_menu_key(menu_key)

    def _allows(self, menu_key: str, action: str) -> bool:
        master = master_for_menu_key(menu_key)
        if master is None:
            # Screens outside the master module are not part of the client's
            # rights model yet; they follow the login itself.
            return True
        return self.rights.allows(master, action)

    def can_view(self, menu_key: str) -> bool:
        return self._allows(menu_key, "display")

    def can_add(self, menu_key: str) -> bool:
        return self._allows(menu_key, "add")

    def can_edit(self, menu_key: str) -> bool:
        return self._allows(menu_key, "edit")

    def can_delete(self, menu_key: str) -> bool:
        return self._allows(menu_key, "delete")

    def can_print(self, menu_key: str) -> bool:
        return self._allows(menu_key, "print")


class AuthError(Exception):
    pass


def authenticate(session: Session, username: str, password: str) -> CurrentUser:
    user = session.scalar(select(User).where(User.username == username))
    if user is not None and user.check_password(password):
        if user.approval_status == "pending":
            raise AuthError("Your login request is waiting for an administrator to accept "
                            "it. Ask them to open Tools ▸ Login Requests.")
        if user.approval_status == "rejected":
            raise AuthError("Your login request was not accepted. Speak to the administrator.")
    if user is None or not user.is_active or not user.check_password(password):
        raise AuthError("Invalid username or password.")

    user.last_login = datetime.utcnow()
    session.commit()

    return CurrentUser(
        id=user.id,
        username=user.username,
        full_name=user.full_name or user.username,
        is_superuser=user.is_superuser,
        role_name=user.role.name if user.role else None,
        rights=load_rights(session, user),
    )


def request_login(session: Session, username: str, full_name: str, password: str,
                  mobile: str = "", note: str = "") -> User:
    """A login asked for from the login screen: made inactive, waiting for an
    administrator (Tools ▸ Login Requests)."""
    username, full_name = (username or "").strip(), (full_name or "").strip()
    if not username or not full_name:
        raise AuthError("Enter your name and the User ID you want.")
    if len(password or "") < 4:
        raise AuthError("The password must be at least 4 characters.")
    if session.scalar(select(User).where(User.username == username)) is not None:
        raise AuthError("That User ID is taken - choose another.")
    user = User(username=username, full_name=full_name, mobile_number=(mobile or "").strip(),
                is_active=False, is_superuser=False, approval_status="pending",
                request_note=(note or "").strip()[:200], requested_at=datetime.now())
    user.set_password(password)
    session.add(user)
    session.commit()
    return user


def pending_requests(session: Session) -> list[User]:
    return list(session.scalars(select(User).where(User.approval_status == "pending")
                                .order_by(User.requested_at)))


def decide_request(session: Session, user_id: int, accept: bool, role_id: int | None,
                   by: str) -> User:
    """Accept (active, with the role chosen) or reject a login request."""
    user = session.get(User, user_id)
    if user is None or user.approval_status != "pending":
        raise AuthError("That request is no longer waiting.")
    if accept:
        user.approval_status, user.is_active, user.role_id = "approved", True, role_id
    else:
        user.approval_status, user.is_active = "rejected", False
    user.approved_by = (by or "")[:80]
    session.commit()
    return user


DEFAULT_ADMIN = ("admin", "admin")


def default_admin_open(session: Session) -> bool:
    """True while the first-run login admin / admin still works - only then
    does the login screen mention it."""
    user = session.scalar(select(User).where(User.username == DEFAULT_ADMIN[0]))
    return bool(user is not None and user.is_active and user.check_password(DEFAULT_ADMIN[1]))


def is_default_login(username: str, password: str) -> bool:
    return (username.strip(), password) == DEFAULT_ADMIN


def change_password(session: Session, user_id: int, old_pw: str, new_pw: str) -> None:
    user = session.get(User, user_id)
    if user is None or not user.check_password(old_pw):
        raise AuthError("Current password is incorrect.")
    if len(new_pw) < 4:
        raise AuthError("New password must be at least 4 characters.")
    if new_pw == old_pw or new_pw.lower() == user.username.lower():
        raise AuthError("Choose a new password - not the old one or the User ID.")
    user.set_password(new_pw)
    session.commit()


# The user logged in to this running app - for "entered by" on records that
# keep it (Daily Metal Rate, 2 Oct T-13). Set once by the main window.
_SESSION_USER: CurrentUser | None = None


def set_session_user(user: CurrentUser | None) -> None:
    global _SESSION_USER
    _SESSION_USER = user


def session_user() -> CurrentUser | None:
    return _SESSION_USER
