"""CSP violation reports: accepted without login, logged without paths, queries (tokens) or code samples."""
import json
import logging

from .test_integration import client  # noqa: F401  (fixture re-use)


def test_csp_report_is_logged_without_sensitive_parts(client, caplog):  # noqa: F811
    report = {"csp-report": {
        "document-uri": "http://localhost:8080/review?token=SECRET-TOKEN",
        "effective-directive": "font-src",
        "blocked-uri": "https://fonts.gstatic.com/s/fraunces.woff2?x=SECRET-Q",
        "script-sample": "alert('सुनीता')",
        "disposition": "report",
    }}
    with caplog.at_level(logging.WARNING, logger="JanVaani.csp"):
        r = client.post("/api/csp-report", content=json.dumps(report), headers={"Content-Type": "application/csp-report"})
    assert r.status_code == 204
    line = next(rec.getMessage() for rec in caplog.records if rec.name == "JanVaani.csp")
    assert "directive=font-src" in line and "blocked=https://fonts.gstatic.com" in line and "page=/review" in line
    assert "SECRET" not in line and "सुनीता" not in line and "woff2" not in line


def test_reporting_api_format_and_bad_input(client, caplog):  # noqa: F811
    body = [{"type": "csp-violation", "body": {"effectiveDirective": "connect-src", "blockedURL": "wss://evil.example/x",
                                               "documentURL": "http://localhost/"}}]
    with caplog.at_level(logging.WARNING, logger="JanVaani.csp"):
        assert client.post("/api/csp-report", content=json.dumps(body),
                           headers={"Content-Type": "application/reports+json"}).status_code == 204
    assert any("blocked=wss://evil.example" in r.getMessage() for r in caplog.records)
    assert client.post("/api/csp-report", content=b"not json").status_code == 204
    assert client.post("/api/csp-report", content=b"x" * 20000).status_code == 413
