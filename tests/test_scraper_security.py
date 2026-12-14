"""Security regression tests for watcher/scraper.py (2026-12-14 audit).

No network: HTTP is faked with in-memory session/response doubles.
Covers: URL allowlist, ID normalization (:443/query must not split
notice IDs), detail-page ref revalidation, hostile-HTML attachment
filtering, XXE non-resolution, redirect/body/deadline caps, and
text sanitization/caps.
"""
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import scraper  # noqa: E402


def make_ref(details_url="https://www.aiub.edu/notices/2026/test-notice"):
    return scraper.NoticeRef(
        notice_id="a" * 64,
        details_url=details_url,
        date_raw="10 Dec 2026",
        published_date="2026-12-10",
        truncated_title="Test",
        list_summary="Summary",
    )


# ---------- URL allowlist ----------

@pytest.mark.parametrize("url", [
    "javascript:alert(1)",
    "file:///etc/passwd",
    "intent://evil.com/#Intent;scheme=https;end",
    "https://www.aiub.edu@evil.com/files/uploads/x.pdf",
    "//evil.com/files/uploads/x.pdf",
    "https://www.aiub.edu%2e.evil.com/x",
    "https://www.aiub.edu./x",
    "https://www.aiub.edu:8443/x",
    "https://evil.com/files/uploads/x.pdf",
    "https://www.aiub.edu\\@evil.com/",
    "https://sub.aiub.edu/x",
    "",
])
def test_aiub_https_url_rejects_hostile(url):
    assert scraper.aiub_https_url(url) is None


@pytest.mark.parametrize("url,expected_prefix", [
    ("https://www.aiub.edu/notices/x", "https://www.aiub.edu/notices/x"),
    ("http://www.aiub.edu/notices/x", "https://www.aiub.edu/notices/x"),
    ("/Files/Uploads/a.pdf", "https://www.aiub.edu/Files/Uploads/a.pdf"),
])
def test_aiub_https_url_accepts_aiub(url, expected_prefix):
    out = scraper.aiub_https_url(url)
    assert out is not None and out.startswith(expected_prefix)


# ---------- ID normalization (regression: explicit :443 split IDs) ----------

def test_normalize_drops_default_port_query_fragment_and_case():
    a = scraper.normalize_details_url("https://WWW.Aiub.Edu:443/notices/Foo/?q=1#frag")
    b = scraper.normalize_details_url("https://www.aiub.edu/notices/Foo")
    assert a == b == "https://www.aiub.edu/notices/Foo"


def test_notice_id_stable_across_port_and_query_variants():
    assert scraper.notice_id_for("https://www.aiub.edu:443/notices/foo?x=1") == \
        scraper.notice_id_for("https://www.aiub.edu/notices/foo")


# ---------- parse_detail_page hardening ----------

def test_parse_detail_rejects_off_allowlist_ref():
    ref = make_ref("https://evil.com/notices/x")
    with pytest.raises(ValueError):
        scraper.parse_detail_page("<html><body><h1>T</h1></body></html>", ref)


def test_parse_detail_filters_hostile_attachments():
    html = (
        "<html><body><h1 id='dynamicHeading'>T</h1>"
        "<div class='col-md-8 col-lg-7'>"
        "<a href='https://evil.com/files/uploads/x.pdf'>e</a>"
        "<a href='javascript:alert(1)'>j</a>"
        "<a href='/Files/Uploads/real.pdf'>r</a>"
        "</div></body></html>"
    )
    doc = scraper.parse_detail_page(html, make_ref())
    assert doc["attachmentUrls"] == ["https://www.aiub.edu/Files/Uploads/real.pdf"]
    assert doc["detailsUrl"] == "https://www.aiub.edu/notices/2026/test-notice"


def test_xxe_entity_is_not_resolved():
    html = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE html [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        "<html><body><h1 id='dynamicHeading'>&xxe;</h1></body></html>"
    )
    doc = scraper.parse_detail_page(html, make_ref())
    assert "root:" not in doc["title"]


def test_sanitize_text_strips_bidi_and_controls_and_caps_apply():
    raw = "a" + "‮" + "evil" + "﻿" + " b" + "\x00" + "c"
    assert scraper.sanitize_text(raw) == "aevil bc"
    long_ref = make_ref()
    html = "<html><body><h1 id='dynamicHeading'>" + "T" * 5000 + "</h1></body></html>"
    doc = scraper.parse_detail_page(html, long_ref)
    assert len(doc["title"]) <= scraper.MAX_TITLE_CHARS


# ---------- fetch(): redirect / size / deadline caps ----------

class FakeResponse:
    def __init__(self, chunks=(), status=200, location=None):
        self._chunks = list(chunks)
        self.status_code = status
        self.headers = {"Location": location} if location else {}
        self.encoding = "utf-8"
        self.apparent_encoding = "utf-8"

    @property
    def is_redirect(self):
        return self.status_code in (301, 302, 303, 307, 308)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))

    def iter_content(self, chunk_size=65536):
        yield from self._chunks

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeSession:
    def __init__(self, response):
        self._response = response

    def get(self, url, **kwargs):
        assert kwargs.get("verify") is True
        assert kwargs.get("allow_redirects") is False
        assert kwargs.get("stream") is True
        return self._response


def test_fetch_ok_body():
    s = FakeSession(FakeResponse([b"<html>ok</html>"]))
    assert scraper._fetch_once(s, "https://www.aiub.edu/category/notices") == "<html>ok</html>"


def test_fetch_rejects_off_allowlist_redirect():
    s = FakeSession(FakeResponse(status=302, location="https://evil.com/x"))
    with pytest.raises(requests.RequestException):
        scraper._fetch_once(s, "https://www.aiub.edu/category/notices")


def test_fetch_rejects_oversized_body():
    big = b"x" * (scraper.MAX_RESPONSE_BYTES + 1)
    s = FakeSession(FakeResponse([big]))
    with pytest.raises(requests.RequestException):
        scraper._fetch_once(s, "https://www.aiub.edu/category/notices")


def test_fetch_rejects_slow_drip_past_deadline(monkeypatch):
    ticks = iter([0.0] + [1000.0] * 100)
    monkeypatch.setattr(scraper.time, "monotonic", lambda: next(ticks))
    s = FakeSession(FakeResponse([b"a", b"b", b"c"]))
    with pytest.raises(requests.RequestException):
        scraper._fetch_once(s, "https://www.aiub.edu/category/notices")


def test_fetch_rejects_non_aiub_initial_url():
    with pytest.raises(ValueError):
        scraper._fetch_once(FakeSession(FakeResponse()), "https://evil.com/x")
