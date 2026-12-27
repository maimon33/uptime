import urllib.error
from datetime import datetime, timedelta, timezone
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


def test_special_records_are_never_checked(monitor):
    special = ["__settings__", "__region__us-east-1", "__audit__20260512T213709297820Z#4b0c3401", "__history_day__2026-05-10"]
    items = [{"host_id": host_id, "enabled": True, "url": "https://a"} for host_id in ["real", *special]]

    def scan(**kwargs):
        assert "NOT begins_with(host_id" in kwargs["FilterExpression"]
        excluded = tuple(v for v in kwargs["ExpressionAttributeValues"].values() if isinstance(v, str))
        return {"Items": [item for item in items if not item["host_id"].startswith(excluded)]}

    db = mock.Mock()
    db.Table.return_value.scan.side_effect = scan
    with mock.patch.object(monitor, "_get_dynamodb", return_value=db), \
         mock.patch.object(monitor, "_check_and_record", side_effect=lambda host, run_id: {"host_id": host["host_id"], "status": "up"}):
        result = monitor.handler({}, None)
    assert [r["host_id"] for r in result["results"]] == ["real"]


def _ok_response(status=200):
    resp = mock.MagicMock()
    resp.__enter__.return_value.status = status
    return resp


def _host_with_ssl(monitor, checked_at):
    return {
        "url": "https://example.com",
        "region_statuses": {monitor.MONITOR_REGION: {"ssl_days_remaining": 40, "ssl_checked_at": checked_at}},
    }


def test_ssl_expiry_reused_within_a_day(monitor):
    recent = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    with mock.patch.object(monitor.urllib.request, "urlopen", return_value=_ok_response()), \
         mock.patch.object(monitor, "_ssl_days_remaining") as ssl_check:
        result = monitor._check_http(_host_with_ssl(monitor, recent))
    ssl_check.assert_not_called()
    assert result["ssl_days_remaining"] == 40
    assert result["ssl_checked_at"] == recent


def test_ssl_expiry_refreshed_after_a_day(monitor):
    stale = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    with mock.patch.object(monitor.urllib.request, "urlopen", return_value=_ok_response()), \
         mock.patch.object(monitor, "_ssl_days_remaining", return_value=30):
        result = monitor._check_http(_host_with_ssl(monitor, stale))
    assert result["ssl_days_remaining"] == 30
    assert result["ssl_checked_at"] != stale


def test_expected_redirect_is_not_followed(monitor):
    opener = mock.Mock()
    opener.open.side_effect = _http_error(301)
    with mock.patch.object(monitor.urllib.request, "build_opener", return_value=opener) as build, \
         mock.patch.object(monitor.urllib.request, "urlopen") as urlopen:
        result = monitor._check_http({"url": "http://example.com", "expected_status_code": 301})
    assert monitor._NoRedirect in build.call_args.args
    urlopen.assert_not_called()
    assert result["status"] == "up"
