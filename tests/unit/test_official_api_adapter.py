from pathlib import Path

import httpx

from xbookmark.ingest.official_api import OfficialXAPISource
from xbookmark.models import SourceCursor


def test_official_api_uses_user_oauth_expansions_and_pagination() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.headers["authorization"] == "Bearer user-token"
        if len(requests) == 1:
            assert request.url.path == "/2/users/123/bookmarks"
            assert request.url.params["max_results"] == "100"
            assert "author_id" in request.url.params["expansions"]
            assert "attachments.media_keys" in request.url.params["expansions"]
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "55",
                            "text": "Official API bookmark https://t.co/a",
                            "author_id": "7",
                            "created_at": "2026-08-20T12:00:00.000Z",
                            "conversation_id": "50",
                            "lang": "en",
                            "attachments": {"media_keys": ["3_55"]},
                            "entities": {
                                "urls": [
                                    {
                                        "url": "https://t.co/a",
                                        "expanded_url": "https://example.com/a",
                                        "display_url": "example.com/a",
                                    }
                                ]
                            },
                        }
                    ],
                    "includes": {
                        "users": [{"id": "7", "username": "official", "name": "Official User"}],
                        "media": [
                            {
                                "media_key": "3_55",
                                "type": "photo",
                                "url": "https://pbs.twimg.com/media/55.jpg",
                                "width": 1000,
                                "height": 500,
                            }
                        ],
                    },
                    "meta": {"next_token": "page-2"},
                },
            )
        assert request.url.params["pagination_token"] == "page-2"
        return httpx.Response(200, json={"data": [], "meta": {}})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.x.com")
    source = OfficialXAPISource(user_id="123", access_token="user-token", client=client)

    rows = list(source.iter_bookmarks(None))

    assert len(rows) == 1
    assert rows[0].tweet_id == "55"
    assert rows[0].author.username == "official"
    assert rows[0].media[0].source_url.endswith("55.jpg")
    assert rows[0].links[0].url == "https://example.com/a"
    assert rows[0].source_adapter == "official_api"
    assert source.checkpoint() is None


def test_official_api_starts_from_saved_pagination_cursor() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["pagination_token"] == "resume-me"
        return httpx.Response(200, json={"data": [], "meta": {}})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.x.com")
    source = OfficialXAPISource(user_id="123", access_token="token", client=client)

    assert list(source.iter_bookmarks(SourceCursor(value="resume-me"))) == []
