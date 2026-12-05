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


def _conditional_failure(mgmt):
    return mgmt.ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")


def test_aggregate_skips_deleted_host(mgmt):
    host = {
        "host_id": "h1",
        "current_status": "up",
        "alert_enabled": True,
        "alert_sns_arn": "arn:aws:sns:us-east-1:123456789012:t",
        "alert_after_consecutive_failures": 1,
    }
    db = mock.Mock()
    db.Table.return_value.update_item.side_effect = _conditional_failure(mgmt)
    with mock.patch.object(mgmt, "_send_alert") as send_alert:
        mgmt._apply_aggregate_updates(db, [host], _rows("down"), "2026-12-03T00:00:00Z")
    assert db.Table.return_value.update_item.call_args.kwargs["ConditionExpression"] == "attribute_exists(host_id)"
    send_alert.assert_not_called()


def test_update_deleted_host_returns_404(mgmt):
    db = mock.Mock()
    db.Table.return_value.get_item.return_value = {"Item": {"host_id": "h1", "url": "https://a"}}
    db.Table.return_value.update_item.side_effect = _conditional_failure(mgmt)
    with mock.patch.object(mgmt, "_db", return_value=db):
        assert mgmt._update_host("h1", {"name": "renamed"})["statusCode"] == 404


def test_delete_host_removes_host_before_checks(mgmt):
    calls = []
    hosts, checks = mock.MagicMock(), mock.MagicMock()
    hosts.get_item.return_value = {"Item": {"host_id": "h1"}}
    hosts.delete_item.side_effect = lambda **kw: calls.append("host")
    checks.query.side_effect = lambda **kw: calls.append("checks") or {
        "Items": [{"host_id": "h1", "checked_at": str(i)} for i in range(3)]
    }
    db = mock.Mock()
    db.Table.side_effect = lambda name: hosts if name == mgmt.HOSTS_TABLE else checks
    with mock.patch.object(mgmt, "_db", return_value=db), \
         mock.patch.object(mgmt, "_audit_event"), \
         mock.patch.object(mgmt, "_log_dynamodb_write") as log_write:
        assert mgmt._delete_host("h1")["statusCode"] == 204
    assert calls == ["host", "checks"]
    assert checks.batch_writer.return_value.__enter__.return_value.delete_item.call_count == 3
    assert log_write.call_count == 2


def test_tcp_host_requires_port(mgmt):
    assert mgmt._tcp_url_missing_port("tcp", "db.example.com")
    assert not mgmt._tcp_url_missing_port("tcp", "db.example.com:5432")
    assert not mgmt._tcp_url_missing_port("tcp", "tcp://db.example.com:5432")
    assert not mgmt._tcp_url_missing_port("http", "https://example.com")
    with mock.patch.object(mgmt, "_db"):
        response = mgmt._create_host({"name": "db", "url": "db.example.com", "check_type": "tcp"})
    assert response["statusCode"] == 400


CF_IP = "104.16.0.10"


def _cloudflare(mgmt):
    return mock.patch.multiple(mgmt, CLOUDFLARE_ORIGIN_SECRET="s3cret", _cloudflare_networks=[
        mgmt.ipaddress.ip_network(c) for c in mgmt.CLOUDFLARE_FALLBACK_CIDRS
    ])


def test_cloudflare_mode_requires_cloudflare_ip_and_secret(mgmt):
    ok = mgmt._json(200, {"ok": True})
    with _cloudflare(mgmt), mock.patch.object(mgmt, "_route_api", return_value=ok):
        assert mgmt.handler(_event(headers={"x-origin-secret": "s3cret"}, source_ip=CF_IP), None)["statusCode"] == 200
        assert mgmt.handler(_event(headers={"x-origin-secret": "s3cret"}), None)["statusCode"] == 403
        assert mgmt.handler(_event(headers={"x-origin-secret": "wrong"}, source_ip=CF_IP), None)["statusCode"] == 403
        assert mgmt.handler(_event(source_ip=CF_IP), None)["statusCode"] == 403
        assert mgmt.handler(_event(path="/admin", source_ip="203.0.113.5"), None)["statusCode"] == 403


def test_cloudflare_mode_blocks_direct_admin_token(mgmt):
    with _cloudflare(mgmt), mock.patch.object(mgmt, "_get_admin_key", return_value="secret"), \
         mock.patch.object(mgmt, "_route_api", return_value=mgmt._json(200, {"ok": True})):
        assert mgmt.handler(_event(headers={"authorization": "Bearer secret"}), None)["statusCode"] == 403


def test_cloudflare_mode_allowlist_uses_connecting_ip(mgmt):
    headers = {"x-origin-secret": "s3cret", "cf-connecting-ip": "198.51.100.7"}
    with _cloudflare(mgmt), mock.patch.object(mgmt, "ADMIN_ALLOWED_IP_CIDRS", ["198.51.100.0/24"]):
        assert mgmt._admin_ip_allowed(_event(headers=headers, source_ip=CF_IP))
        assert not mgmt._admin_ip_allowed(_event(headers={**headers, "cf-connecting-ip": "203.0.113.9"}, source_ip=CF_IP))


def test_connecting_ip_header_ignored_outside_cloudflare(mgmt):
    assert mgmt._client_ip(_event(headers={"cf-connecting-ip": "198.51.100.7"})) == "203.0.113.5"


def test_cloudflare_ranges_fall_back_when_fetch_fails(mgmt):
    with mock.patch.object(mgmt, "_cloudflare_networks", None), \
         mock.patch.object(mgmt.urllib.request, "urlopen", side_effect=OSError("offline")):
        networks = mgmt._cloudflare_network_list()
    assert len(networks) == len(mgmt.CLOUDFLARE_FALLBACK_CIDRS)


ALERT_SETTINGS = {
    "notifications_slack_enabled": True,
    "notifications_slack_webhook_url": "https://hooks.slack.com/services/T/B/X",
    "notifications_webhook_enabled": True,
    "notifications_webhook_url": "https://example.com/hook",
    "notifications_webhook_secret": "shh",
}
ALERT_HOST = {
    "host_id": "h1", "name": "api", "url": "https://api.example.com",
    "alert_enabled": True, "alert_sns_arn": "arn:aws:sns:us-east-1:123456789012:t",
    "alert_slack": True, "alert_webhook": True,
}


def _send(mgmt, host=ALERT_HOST, settings=ALERT_SETTINGS, urlopen_side_effect=None):
    posted = []

    def fake_urlopen(request, timeout):
        posted.append(request)
        if urlopen_side_effect and urlopen_side_effect(request):
            raise OSError("boom")
        return mock.MagicMock()

    sns = mock.Mock()
    with mock.patch.object(mgmt, "_load_settings_item", return_value=dict(settings)), \
         mock.patch.object(mgmt, "_sns_client", return_value=sns), \
         mock.patch.object(mgmt, "_audit_event") as audit, \
         mock.patch.object(mgmt.urllib.request, "urlopen", side_effect=fake_urlopen):
        mgmt._send_alert(host, _rows("down"), "DOWN")
    return sns, posted, audit


def test_alert_fans_out_to_all_channels(mgmt):
    sns, posted, _ = _send(mgmt)
    sns.publish.assert_called_once()
    slack, hook = posted
    assert slack.full_url == ALERT_SETTINGS["notifications_slack_webhook_url"]
    assert json.loads(slack.data)["text"].startswith("*[DOWN] api*")
    body = json.loads(hook.data)
    assert body["event"] == "DOWN" and body["host_id"] == "h1" and body["regions"][0]["status"] == "down"
    expected = "sha256=" + mgmt.hmac.new(b"shh", hook.data, mgmt.hashlib.sha256).hexdigest()
    assert hook.get_header("X-uptime-signature") == expected


def test_webhook_unsigned_without_secret(mgmt):
    _, posted, _ = _send(mgmt, settings={**ALERT_SETTINGS, "notifications_webhook_secret": ""})
    assert posted[1].get_header("X-uptime-signature") is None


def test_failed_channel_does_not_block_others(mgmt):
    sns, posted, audit = _send(mgmt, urlopen_side_effect=lambda r: "slack" in r.full_url)
    assert len(posted) == 2
    statuses = {c.kwargs["channel"]: c.kwargs.get("status", "ok") for c in audit.call_args_list}
    assert statuses == {"sns": "ok", "slack": "error", "webhook": "ok"}


def test_globally_disabled_channels_are_skipped(mgmt):
    settings = {**ALERT_SETTINGS, "notifications_slack_enabled": False, "notifications_webhook_url": ""}
    sns, posted, _ = _send(mgmt, settings=settings)
    sns.publish.assert_called_once()
    assert posted == []


def test_host_has_alerts(mgmt):
    assert mgmt._host_has_alerts({"alert_slack": True})
    assert mgmt._host_has_alerts({"alert_enabled": True, "alert_sns_arn": "arn"})
    assert not mgmt._host_has_alerts({"alert_enabled": True, "alert_sns_arn": ""})


def test_channel_urls_must_be_https(mgmt):
    with mock.patch.object(mgmt, "_load_settings_item", return_value={}), mock.patch.object(mgmt, "_save_settings_item"):
        assert mgmt._update_settings({"notifications_webhook_url": "http://example.com"})["statusCode"] == 400
        assert mgmt._update_settings({"notifications_webhook_url": "https://example.com"})["statusCode"] == 200


def test_settings_log_redacts_channel_secrets(mgmt):
    with mock.patch.object(mgmt, "_db"), mock.patch.object(mgmt, "_log_dynamodb_write") as log_write:
        mgmt._save_settings_item(dict(ALERT_SETTINGS))
    logged = log_write.call_args.kwargs["item"]
    assert logged["notifications_slack_webhook_url"] == "***"
    assert logged["notifications_webhook_secret"] == "***"


def _test_notification(mgmt, body, urlopen_error=None):
    posted = []

    def fake_urlopen(request, timeout):
        posted.append(request)
        if urlopen_error:
            raise urlopen_error
        return mock.MagicMock()

    with mock.patch.object(mgmt, "_audit_event"), \
         mock.patch.object(mgmt.urllib.request, "urlopen", side_effect=fake_urlopen):
        response = mgmt._route_api("POST", "/api/notifications/test", {"body": json.dumps(body)})
    return response, posted


def test_test_notification_slack(mgmt):
    response, posted = _test_notification(mgmt, {"channel": "slack", "url": "https://hooks.slack.com/x"})
    assert response["statusCode"] == 200
    assert "[TEST]" in json.loads(posted[0].data)["text"]


def test_test_notification_webhook_is_signed(mgmt):
    response, posted = _test_notification(mgmt, {"channel": "webhook", "url": "https://example.com/h", "secret": "k"})
    assert response["statusCode"] == 200
    assert json.loads(posted[0].data)["event"] == "TEST"
    assert posted[0].get_header("X-uptime-signature").startswith("sha256=")


def test_test_notification_rejects_bad_input(mgmt):
    assert _test_notification(mgmt, {"channel": "slack", "url": "http://x"})[0]["statusCode"] == 400
    assert _test_notification(mgmt, {"channel": "sms", "url": "https://x"})[0]["statusCode"] == 400


def test_test_notification_reports_failure(mgmt):
    response, _ = _test_notification(mgmt, {"channel": "slack", "url": "https://hooks.slack.com/x"}, OSError("refused"))
    assert response["statusCode"] == 502
    assert "refused" in json.loads(response["body"])["error"]


def test_record_stack_diff_is_direct_invoke_only(mgmt):
    with mock.patch.object(mgmt, "_load_settings_item", return_value={"host_id": "__settings__", "status_page_title": "x"}), \
         mock.patch.object(mgmt, "_save_settings_item") as save:
        result = mgmt.handler({"action": "record_stack_diff", "changes": ["Modify AWS::IAM::Role ManagementRole"], "sha": "abc"}, None)
    assert result == {"pending": 1}
    saved = save.call_args[0][0]
    assert saved["stack_pending_changes"] == ["Modify AWS::IAM::Role ManagementRole"]
    assert saved["stack_checked_sha"] == "abc"
    assert saved["status_page_title"] == "x"

    with mock.patch.object(mgmt, "_load_settings_item", return_value={}), mock.patch.object(mgmt, "_save_settings_item") as save:
        mgmt._update_settings({"stack_pending_changes": []})
    save.assert_not_called()
