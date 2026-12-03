import json
from unittest import mock


def _rows(*statuses, latency=100):
    return [
        {"host_id": "h1", "region": f"r{i}", "status": status, "latency_ms": latency}
        for i, status in enumerate(statuses)
    ]


def _event(path="/api/hosts", headers=None, query="", source_ip="203.0.113.5"):
    return {
        "rawPath": path,
        "rawQueryString": query,
        "headers": headers or {},
        "requestContext": {"http": {"method": "GET", "sourceIp": source_ip}},
    }


def test_status_quorum(mgmt):
    assert mgmt._aggregate_status(_rows("down")) == "down"
    assert mgmt._aggregate_status(_rows("down", "up")) == "degraded"
    assert mgmt._aggregate_status(_rows("down", "down", "up")) == "down"
    assert mgmt._aggregate_status(_rows("down", "up", "up")) == "degraded"
    assert mgmt._aggregate_status(_rows("up", "up")) == "up"


def _apply(mgmt, host, rows):
    db = mock.Mock()
    with mock.patch.object(mgmt, "_send_alert") as send_alert:
        mgmt._apply_aggregate_updates(db, [host], rows, "2026-12-03T00:00:00Z")
    update = db.Table.return_value.update_item.call_args.kwargs
    names = update["ExpressionAttributeNames"]
    values = update["ExpressionAttributeValues"]
    written = {names[f"#k{i}"]: values[f":v{i}"] for i in range(len(names))}
    return written, send_alert


def test_unknown_to_down_alerts(mgmt):
    host = {
        "host_id": "h1",
        "name": "h1",
        "current_status": "unknown",
        "alert_enabled": True,
        "alert_sns_arn": "arn:aws:sns:us-east-1:123456789012:t",
        "alert_after_consecutive_failures": 1,
    }
    written, send_alert = _apply(mgmt, host, _rows("down"))
    assert written["current_status"] == "down"
    send_alert.assert_called_once()
    assert send_alert.call_args.args[2] == "DOWN"



def test_down_to_degraded_sends_recovered(mgmt):
    host = {
        "host_id": "h1",
        "name": "h1",
        "current_status": "down",
        "alert_enabled": True,
        "alert_sns_arn": "arn:aws:sns:us-east-1:123456789012:t",
    }
    _, send_alert = _apply(mgmt, host, _rows("down", "up"))
    send_alert.assert_called_once()
    assert send_alert.call_args.args[2] == "RECOVERED"

def test_average_latency_excludes_failed_checks(mgmt):
    rows = _rows("up", "up", "down")
    rows[0]["latency_ms"] = 100
    rows[1]["latency_ms"] = 200
    rows[2]["latency_ms"] = 10000
    written, _ = _apply(mgmt, {"host_id": "h1", "current_status": "up"}, rows)
    assert written["last_latency_ms"] == 150


def test_admin_key_not_accepted_from_query(mgmt):
    with mock.patch.object(mgmt, "_get_admin_key", return_value="secret"), \
         mock.patch.object(mgmt, "_route_api", return_value=mgmt._json(200, {"ok": True})):
        assert mgmt.handler(_event(query="key=secret"), None)["statusCode"] == 401
        assert mgmt.handler(_event(headers={"authorization": "Bearer secret"}), None)["statusCode"] == 200


def test_ip_allowlist_ignores_spoofed_headers(mgmt):
    spoofed = {
        "x-forwarded-for": "10.1.1.1",
        "cloudfront-viewer-address": "10.1.1.1:443",
        "via": "1.1 abc.cloudfront.net (CloudFront)",
        "x-amz-cf-id": "abc",
    }
    with mock.patch.object(mgmt, "ADMIN_ALLOWED_IP_CIDRS", ["10.0.0.0/8"]):
        assert not mgmt._admin_ip_allowed(_event(headers=spoofed, source_ip="203.0.113.5"))
        assert mgmt._admin_ip_allowed(_event(source_ip="10.2.3.4"))


def test_500_hides_traceback(mgmt, capsys):
    with mock.patch.object(mgmt, "_auth", return_value=True), \
         mock.patch.object(mgmt, "_route_api", side_effect=RuntimeError("sensitive detail")):
        response = mgmt.handler(_event(), None)
    assert response["statusCode"] == 500
    assert "sensitive detail" not in response["body"]
    assert "Traceback" not in response["body"]
    assert set(json.loads(response["body"])) == {"error", "request_id"}
    assert "sensitive detail" in capsys.readouterr().out
