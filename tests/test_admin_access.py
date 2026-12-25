"""Admin routes must refuse everyone except a SUPER_ADMIN."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.database import get_db
from app.main import app
from app.models.user import User, UserRole
from app.schemas.user import UserCreate
from app.services import auth_service
from app.utils import security


@pytest.fixture()
def client_and_session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    models.Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    yield TestClient(app, raise_server_exceptions=False), Session
    app.dependency_overrides.pop(get_db, None)


def _headers(Session, role):
    with Session() as db:
        user = User(
            email=f"{uuid4()}@example.com",
            password_hash="x",
            full_name="Test User",
            role=role,
        )
        db.add(user)
        db.commit()
        token = security.create_access_token(subject=user.id, claims={})
    return {"Authorization": f"Bearer {token}"}


ADMIN_CALLS = [
    ("GET", "/admin/users", None),
    ("PATCH", "/admin/users/nobody", {}),
    ("DELETE", "/admin/users/nobody", None),
    ("POST", "/admin/promote-user", {"email": "nobody@example.com"}),
]


@pytest.mark.parametrize("method,url,body", ADMIN_CALLS)
def test_admin_routes_need_super_admin(client_and_session, method, url, body):
    client, Session = client_and_session

    assert client.request(method, url, json=body).status_code == 401
    for role in (UserRole.MEMBER, UserRole.ADMIN):
        response = client.request(method, url, json=body, headers=_headers(Session, role))
        assert response.status_code == 403
    allowed = client.request(
        method, url, json=body, headers=_headers(Session, UserRole.SUPER_ADMIN)
    )
    assert allowed.status_code not in (401, 403)


def test_bootstrap_admin_is_gone(client_and_session):
    client, _ = client_and_session
    assert client.get("/admin/bootstrap-admin").status_code == 404
    assert client.get("/docs").status_code == 200


def test_new_accounts_are_members(client_and_session):
    _, Session = client_and_session
    payload = UserCreate(
        email="new@example.com", password="a-long-test-password", fullName="New User"
    )
    with Session() as db:
        assert auth_service.create_user(db, payload).role == UserRole.MEMBER
