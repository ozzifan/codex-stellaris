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
