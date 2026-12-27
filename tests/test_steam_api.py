import json
from pathlib import Path

import httpx
import pytest

from stellaris_codex.playsets.steam_api import SteamWorkshopClient, extract_collection_id


def test_steam_batch_collection_and_offline_fallback(tmp_path: Path):
    assert extract_collection_id("https://steamcommunity.com/sharedfiles/filedetails/?id=123456789") == "123456789"
    assert extract_collection_id("123456789") == "123456789"
    with pytest.raises(ValueError):
        extract_collection_id("not-a-collection")

    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, request.content.decode()))
        if "GetPublishedFileDetails" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "response": {
                        "publishedfiledetails": [
                            {
                                "publishedfileid": "100",
                                "title": "Mod 100",
                                "time_updated": 1700000100,
                                "description": "desc",
                            }
                        ]
                    }
                },
            )
        return httpx.Response(
            200,
            json={"response": {"collectiondetails": [{"result": 1, "children": [{"publishedfileid": "100"}]}]}},
        )

    cache_path = tmp_path / "steam_meta.json"
    client = SteamWorkshopClient(cache_path, transport=httpx.MockTransport(handler))
    res = client.fetch_published_file_details([str(i) for i in range(105)])
    assert len(calls) == 2  # 100 + 5 chunking
    assert res["100"]["title"] == "Mod 100"
    col = client.fetch_collection_details("999")
    assert col == ["100"]
    assert cache_path.exists()

    # Offline fallback on httpx.HTTPError returns cached data + warning
    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network down", request=request)

    offline_client = SteamWorkshopClient(cache_path, transport=httpx.MockTransport(failing_handler))
    cached_res = offline_client.fetch_published_file_details(["100"])
    assert cached_res["100"]["title"] == "Mod 100"
    assert len(offline_client.last_warnings) >= 1

    cached_col = offline_client.fetch_collection_details("999")
    assert cached_col == ["100"]
    assert len(offline_client.last_warnings) >= 1


def test_steam_persists_result_and_handles_missing_result(tmp_path: Path):
    import json

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "response": {
                    "publishedfiledetails": [
                        {
                            "publishedfileid": "100",
                            "result": 9,
                            "title": "Delisted Mod",
                            "time_updated": 1700000100,
                            "description": "",
                        },
                        {
                            "publishedfileid": "200",
                            "result": 1,
                            "title": "Active Mod",
                            "time_updated": 1700000200,
                            "description": "ok",
                        },
                        {
                            "publishedfileid": "300",
                            "title": "No Result Field",
                            "time_updated": 1700000300,
                            "description": "ok",
                        },
                    ]
                }
            },
        )

    cache_path = tmp_path / "steam_meta.json"
    client = SteamWorkshopClient(cache_path, transport=httpx.MockTransport(handler))
    res = client.fetch_published_file_details(["100", "200", "300"])
    assert res["100"]["result"] == 9
    assert res["200"]["result"] == 1
    assert res["300"]["result"] == 1

    persisted = json.loads(cache_path.read_text(encoding="utf-8"))
    assert persisted["items"]["100"]["result"] == 9
    assert persisted["items"]["200"]["result"] == 1
    assert persisted["items"]["300"]["result"] == 1

    # Older cached entry lacking "result" should still load cleanly offline
    persisted["items"]["400"] = {
        "publishedfileid": "400",
        "title": "Legacy Cached Mod",
        "description": "legacy",
    }
    cache_path.write_text(json.dumps(persisted), encoding="utf-8")

    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network down", request=request)

    offline_client = SteamWorkshopClient(cache_path, transport=httpx.MockTransport(failing_handler))
    offline_res = offline_client.fetch_published_file_details(["400", "100"])
    assert offline_res["400"]["title"] == "Legacy Cached Mod"
    assert offline_res["100"]["result"] == 9



@pytest.mark.parametrize(
    "content",
    [
        "[]",
        "null",
        "{ not json",
        '{"items": [], "collections": 5}',
        '{"items": {"100": "text", "200": null}}',
    ],
)
def test_misshapen_cache_file_counts_as_empty(tmp_path: Path, content: str):
    cache_path = tmp_path / "steam_meta.json"
    cache_path.write_text(content, encoding="utf-8")
    offline = httpx.MockTransport(lambda request: httpx.Response(500))
    client = SteamWorkshopClient(cache_path, transport=offline)
    assert client.cached_items() == {}
    assert client.fetch_published_file_details(["100"]) == {}
    assert client.fetch_collection_details("999") == []


def test_non_numeric_update_time_is_dropped_and_good_entries_are_kept(tmp_path: Path):
    cache_path = tmp_path / "steam_meta.json"
    items = {"1": {"title": "A", "time_updated": "soon"}, "2": [], "3": {"time_updated": 7}}
    cache_path.write_text(json.dumps({"items": items}), encoding="utf-8")
    assert SteamWorkshopClient(cache_path).cached_items() == {
        "1": {"title": "A", "time_updated": None},
        "3": {"time_updated": 7},
    }


@pytest.mark.parametrize(
    "body",
    [
        [],
        {"response": []},
        {"response": {"publishedfiledetails": ["x"], "collectiondetails": ["x"]}},
        {"response": {"publishedfiledetails": None, "collectiondetails": 5}},
    ],
)
def test_misshapen_steam_response_uses_the_cache(tmp_path: Path, body: object):
    cache_path = tmp_path / "steam_meta.json"
    cache_path.write_text(
        json.dumps({"items": {"100": {"title": "Old"}}, "collections": {"999": ["100"]}}),
        encoding="utf-8",
    )
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    client = SteamWorkshopClient(cache_path, transport=transport)
    assert client.fetch_published_file_details(["100"]) == {"100": {"title": "Old"}}
    assert client.last_warnings
    assert client.fetch_collection_details("999") == ["100"]
    assert client.last_warnings


def test_cache_is_parsed_once_until_the_file_changes(tmp_path: Path, monkeypatch):
    cache_path = tmp_path / "steam_meta.json"
    cache_path.write_text(json.dumps({"items": {"1": {"title": "A"}}}), encoding="utf-8")
    entry = {"publishedfileid": "2", "title": "B"}
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"response": {"publishedfiledetails": [entry]}})
    )
    client = SteamWorkshopClient(cache_path, transport=transport)
    first = client.cached_items()
    assert client.cached_items() is first

    client.fetch_published_file_details(["2"])
    assert client.cached_items().keys() == {"1", "2"}
    assert first.keys() == {"1"}  # a reader that still holds the old map never sees it change

    cache_path.write_text("{}", encoding="utf-8")
    assert client.cached_items() == {}
