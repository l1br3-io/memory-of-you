"""Tests for memory_of_you.api.frontend: the built page is served at `/` under the API routes, and a missing build says how to make one."""

import logging

import pytest

from tests.memory_of_you.api.conftest import (
    BUILD_404,
    DECOY,
    PAGE,
    SCRIPT,
    envelope,
)
from tests.memory_of_you.api.test_middleware import carrying

BUILD_COMMAND = "just web-build"
NOTICE = f'api.startup page=missing build="{BUILD_COMMAND}"'
NOT_FOUND = {
    "error": {"code": "NOT_FOUND", "message": "There is nothing at this address."}
}
BROWSER = {
    "accept": "text/html,application/xhtml+xml,*/*;q=0.8"
}  # what a browser asks with when it opens a page


def notices(caplog) -> list[str]:
    """The lines the app logged at start-up about the page."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("memory_of_you") and "page=" in record.getMessage()
    ]


# ---- The first test of the area ----


def test_the_built_page_is_served_at_the_root_and_the_api_still_answers(api):
    api.build_the_page()

    with api.serving() as client:
        page = client.get("/")
        health = client.get("/api/health")

    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert PAGE in page.text
    assert health.headers["content-type"] == "application/json"
    assert health.json()["status"] == "OK"


# ---- The API wins over the page ----


def test_an_api_route_answers_where_a_file_of_its_name_is(api):
    api.build_the_page()

    with api.serving() as client:
        health = client.get("/api/health")
        wrong_method = client.get("/api/answers")

    assert DECOY not in health.text
    assert health.json()["status"] == "OK"
    assert wrong_method.status_code == 405
    assert wrong_method.headers["allow"] == "POST"
    assert envelope(wrong_method)["code"] == "METHOD_NOT_ALLOWED"


@pytest.mark.parametrize("headers", [{}, BROWSER], ids=["any client", "a browser"])
def test_a_missing_path_is_the_envelope_with_a_build_present(api, headers):
    api.build_the_page()

    with api.serving() as client:
        unknown_api_path = client.get("/api/nope", headers=headers)
        unknown_page_path = client.get("/nope", headers=headers)

    for response in (unknown_api_path, unknown_page_path):
        assert response.status_code == 404
        assert response.json() == NOT_FOUND


# ---- What the page serves ----


def test_the_page_serves_its_own_files(api):
    api.build_the_page()

    with api.serving() as client:
        script = client.get("/assets/app.js")

    assert script.status_code == 200
    assert script.text == SCRIPT


def test_the_page_carries_the_security_headers(api):
    api.build_the_page()

    with api.serving() as client:
        page = client.get("/")

    carrying(page, 200)


def test_only_get_and_head_reach_the_page(api):
    api.build_the_page()

    with api.serving() as client:
        head = client.head("/")
        post = client.post("/")

    assert head.status_code == 200
    assert head.content == b""
    assert post.status_code == 405
    assert envelope(post)["code"] == "METHOD_NOT_ALLOWED"


# ---- Without a build ----


def test_without_a_build_a_notice_names_the_command_and_the_root_is_the_envelope(
    api, caplog
):
    with caplog.at_level(logging.INFO, logger="memory_of_you"), api.serving() as client:
        response = client.get("/")

    assert response.status_code == 404
    assert response.json() == NOT_FOUND
    assert notices(caplog) == [NOTICE]


def test_no_page_is_served_when_none_is_configured_even_where_a_build_is(api, caplog):
    api.build_the_page()

    with (
        caplog.at_level(logging.INFO, logger="memory_of_you"),
        api.serving(api.settings(web_dist=None)) as client,
    ):
        response = client.get("/")
        missing = client.get("/nope")

    assert response.status_code == 404
    assert response.json() == NOT_FOUND
    assert envelope(missing)["code"] == "NOT_FOUND"
    assert notices(caplog) == []  # off on purpose is not a build that is missing


def test_with_a_build_no_notice_is_written(api, caplog):
    api.build_the_page()

    with caplog.at_level(logging.INFO, logger="memory_of_you"), api.serving() as client:
        client.get("/")

    assert notices(caplog) == []


def test_the_builds_own_404_page_is_a_file_and_not_the_answer_to_a_missing_path(api):
    api.build_the_page()

    with api.serving() as client:
        asked_for = client.get("/404.html")
        missing = client.get("/nope", headers=BROWSER)

    assert asked_for.status_code == 200
    assert asked_for.text == BUILD_404
    assert missing.json() == NOT_FOUND
