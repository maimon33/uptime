import urllib.error
from unittest import mock


def _http_error(code):
    return urllib.error.HTTPError("https://example.com", code, "error", {}, None)


def test_expected_non_2xx_status_is_up(monitor):
    with mock.patch.object(monitor.urllib.request, "urlopen", side_effect=_http_error(401)):
        result = monitor._check_http({"url": "https://example.com", "expected_status_code": 401})
    assert result["status"] == "up"
    assert result["status_code"] == 401


def test_unexpected_non_2xx_status_is_down(monitor):
    with mock.patch.object(monitor.urllib.request, "urlopen", side_effect=_http_error(500)):
        result = monitor._check_http({"url": "https://example.com", "expected_status_code": 200})
    assert result["status"] == "down"
    assert result["status_code"] == 500


def test_host_scan_follows_pagination(monitor):
    table = mock.Mock()
    table.scan.side_effect = [
        {"Items": [{"host_id": "a", "url": "https://a"}], "LastEvaluatedKey": {"host_id": "a"}},
        {"Items": [{"host_id": "b", "url": "https://b"}]},
    ]
    db = mock.Mock()
    db.Table.return_value = table
    with mock.patch.object(monitor, "_get_dynamodb", return_value=db), \
         mock.patch.object(monitor, "_check_and_record", side_effect=lambda host, run_id: {"host_id": host["host_id"], "status": "up"}):
        result = monitor.handler({"force_check": True}, None)
    assert sorted(r["host_id"] for r in result["results"]) == ["a", "b"]
    assert table.scan.call_args_list[1].kwargs["ExclusiveStartKey"] == {"host_id": "a"}
