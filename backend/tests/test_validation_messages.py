"""422 responses carry a readable message, not Pydantic's debug dump.

The frontend shows the message verbatim in its error toast; before this it
read "1 validation error for FetchDataRequest ... https://errors.pydantic.dev/...".
"""

import pytest

from alphalab.api.routes import create_app


@pytest.fixture
def client():
    app = create_app()
    app.config["TESTING"] = True
    return app.test_client()


# B24: client errors keep their status code instead of becoming 500s.


def test_malformed_json_is_400_not_500(client):
    resp = client.post("/api/data/fetch", data="{bad", content_type="application/json")
    assert resp.status_code == 400
    assert resp.get_json()["message"] == "Request body must be a JSON object"


def test_screener_non_numeric_top_n_is_400(client):
    resp = client.post(
        "/api/screener/greenblatt", json={"tickers": ["AAPL"], "top_n": "abc"}
    )
    assert resp.status_code == 400
