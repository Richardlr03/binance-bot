"""Signing in and out through the web API, as a browser would."""

from http.cookies import SimpleCookie

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.deps import AWAY_HEADER, CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE
from app.core.db import Database
from app.core.models import AuditEntry, UserSession
from app.core.settings import Settings
from conftest import ORIGIN, Person
from owner import Clock

OPEN_TO_ANYONE = {("GET", "/api/health"), ("POST", "/api/session")}


def test_signing_in(client: TestClient, person: Person, clock: Clock) -> None:
    response = client.post("/api/session", json=person.form(clock.now))

    assert response.status_code == 200
    assert response.json() == {"username": "tester", "expires_at": "2026-03-09T09:00:00Z"}
    assert client.get("/api/session").json()["username"] == "tester"
    status = client.get("/api/status").json()
    assert status.pop("changed")
    assert status == {
        "environment": "paper",
        "binance_account": "real",
        "binance": "not connected",
    }


def test_cookies_are_locked_down(client: TestClient, person: Person, clock: Clock) -> None:
    response = client.post("/api/session", json=person.form(clock.now))

    cookies = SimpleCookie()
    for header in response.headers.get_list("set-cookie"):
        cookies.load(header)
    assert set(cookies) == {SESSION_COOKIE, CSRF_COOKIE}
    for cookie in cookies.values():
        assert cookie["secure"]
        assert cookie["samesite"] == "strict"
        assert cookie["path"] == "/"
        assert not cookie["domain"]
    assert cookies[SESSION_COOKIE]["httponly"]
    # The page has to read this one, to prove that the request comes from the page.
    assert not cookies[CSRF_COOKIE]["httponly"]


def test_only_hashes_of_tokens_are_stored(signed_in: TestClient, database: Database) -> None:
    with database.begin() as db:
        row = db.scalars(select(UserSession)).one()
    stored = [row.token_hash, row.csrf_hash]
    assert all(len(value) == 32 for value in stored)
    assert signed_in.cookies[SESSION_COOKIE].encode() not in stored
    assert signed_in.cookies[CSRF_COOKIE].encode() not in stored


def test_wrong_details_do_not_say_which_part_was_wrong(
    client: TestClient, person: Person, clock: Clock
) -> None:
    answers = [
        client.post("/api/session", json=person.form(clock.now, **change))
        for change in ({"username": "nobody"}, {"password": "wrong"}, {"code": "abcdef"})
    ]
    assert {answer.status_code for answer in answers} == {401}
    assert {answer.text for answer in answers} == {
        '{"detail":"The username, password or code is wrong."}'
    }
    assert not client.cookies


def test_too_many_wrong_attempts(client: TestClient, person: Person, clock: Clock) -> None:
    for _ in range(5):
        response = client.post("/api/session", json=person.form(clock.now, password="wrong"))
    assert response.status_code == 429
    assert response.headers["retry-after"] == "60"
    assert response.json() == {"detail": "Too many wrong attempts. Try again in 1 minute."}

    response = client.post("/api/session", json=person.form(clock.now, password="wrong"))
    assert response.status_code == 429


def test_every_other_endpoint_needs_a_sign_in(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    endpoints = {
        (method.upper(), path) for path, item in app.openapi()["paths"].items() for method in item
    }
    assert endpoints > OPEN_TO_ANYONE
    for method, path in endpoints - OPEN_TO_ANYONE:
        assert client.request(method, path).status_code == 401, (method, path)


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_the_api_does_not_describe_itself(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 404


def test_changes_need_the_page_token(signed_in: TestClient) -> None:
    for token in ("", "wrong", signed_in.cookies[SESSION_COOKIE]):
        response = signed_in.delete("/api/session", headers={CSRF_HEADER: token})
        assert response.status_code == 403
    assert signed_in.get("/api/session").status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Origin": "https://localhost.evil.example"},
        {"Origin": "http://localhost"},
    ],
)
def test_other_sites_cannot_change_anything(
    signed_in: TestClient, person: Person, clock: Clock, headers: dict[str, str]
) -> None:
    assert signed_in.delete("/api/session", headers=headers).status_code == 403
    form = person.form(clock.now)
    assert signed_in.post("/api/session", json=form, headers=headers).status_code == 403


def test_a_request_without_an_origin(client: TestClient, person: Person, clock: Clock) -> None:
    del client.headers["Origin"]
    form = person.form(clock.now)
    refused = client.post("/api/session", json=form, headers={"Sec-Fetch-Site": "cross-site"})
    assert refused.status_code == 403
    allowed = client.post("/api/session", json=form, headers={"Sec-Fetch-Site": "same-origin"})
    assert allowed.status_code == 200


def test_other_host_names_are_refused(client: TestClient) -> None:
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400


def test_a_copied_cookie_works_until_the_session_ends(signed_in: TestClient) -> None:
    # Proves that the test below really sends its copy.
    copied_cookie = {"Cookie": f"{SESSION_COOKIE}={signed_in.cookies[SESSION_COOKIE]}"}
    signed_in.cookies.clear()
    assert signed_in.get("/api/session").status_code == 401
    assert signed_in.get("/api/session", headers=copied_cookie).status_code == 200


def test_signing_out(signed_in: TestClient, database: Database) -> None:
    copied_cookie = {"Cookie": f"{SESSION_COOKIE}={signed_in.cookies[SESSION_COOKIE]}"}
    assert signed_in.delete("/api/session").status_code == 204
    assert not signed_in.cookies

    # The session itself is over, so a copy of the cookie is worthless.
    assert signed_in.get("/api/session", headers=copied_cookie).status_code == 401
    with database.begin() as db:
        events = list(db.scalars(select(AuditEntry.event).order_by(AuditEntry.id)))
    assert events == ["Account created", "Signed in", "Signed out"]


def test_signing_out_everywhere(
    signed_in: TestClient, settings: Settings, person: Person, clock: Clock
) -> None:
    clock.advance(seconds=30)
    with TestClient(signed_in.app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as other:
        assert other.post("/api/session", json=person.form(clock.now)).status_code == 200
        listed = other.get("/api/sessions").json()
        assert [session["current"] for session in listed] == [True, False]

        assert signed_in.delete("/api/sessions").status_code == 204
        assert other.get("/api/session").status_code == 401
        assert signed_in.get("/api/session").status_code == 401


def test_an_unused_session_ends(signed_in: TestClient, clock: Clock) -> None:
    for _ in range(3):
        clock.advance(hours=11)
        assert signed_in.get("/api/session").status_code == 200
    clock.advance(hours=12)
    assert signed_in.get("/api/session").status_code == 401


def test_a_page_that_is_left_open_does_not_keep_the_session(
    signed_in: TestClient, clock: Clock
) -> None:
    clock.advance(hours=6)
    assert signed_in.get("/api/session").status_code == 200
    for _ in range(11):
        clock.advance(hours=1)
        assert signed_in.get("/api/session", headers={AWAY_HEADER: "1"}).status_code == 200
    clock.advance(hours=1)
    assert signed_in.get("/api/session", headers={AWAY_HEADER: "1"}).status_code == 401


def test_a_session_ends_after_a_week_even_when_used(signed_in: TestClient, clock: Clock) -> None:
    for _ in range(14):
        clock.advance(hours=11.9)
        assert signed_in.get("/api/session").status_code == 200
    clock.advance(hours=1.4)
    assert signed_in.get("/api/session").status_code == 401


def test_bad_requests_do_not_repeat_what_was_typed(client: TestClient) -> None:
    response = client.post("/api/session", json={"username": "a", "password": "hunter2" * 50})
    assert response.status_code == 422
    assert response.json() == {"detail": "Check these fields: code, password."}
    assert "hunter2" not in response.text


def test_answers_are_never_cached(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
