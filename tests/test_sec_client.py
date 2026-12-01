import threading

import pytest
import requests

from backend import sec_client
from backend.config import ConfigError
from backend.sec_client import (
    InvalidTicker, SecClient, SecError, TickerNotFound, normalize_ticker, resolve_ticker,
)
from tests.conftest import NVDA_CIK, TEST_UA, FakeResponse, FakeSession

URL = sec_client.SUBMISSIONS_URL.format(cik=NVDA_CIK)


def client_for(routes, **kwargs):
    session = FakeSession(routes)
    return SecClient(TEST_UA, session=session, **kwargs), session


@pytest.mark.parametrize("bad", ["", "   ", "NV DA", "../etc", "A" * 11, "<script>", "-X", "NV/DA", None])
def test_invalid_tickers_rejected(bad):
    with pytest.raises(InvalidTicker):
        normalize_ticker(bad)


@pytest.mark.parametrize("raw,expected", [(" nvda ", "NVDA"), ("brk-b", "BRK-B"), ("BRK.B", "BRK.B"), ("A" * 10, "A" * 10)])
def test_normalize_ticker(raw, expected):
    assert normalize_ticker(raw) == expected


@pytest.mark.parametrize("ua", ["", "No Email Here", None])
def test_rejects_bad_user_agent(ua):
    with pytest.raises(ConfigError):
        SecClient(ua)


def test_sends_user_agent_and_disables_redirects(fake_time):
    client, session = client_for({URL: FakeResponse(200, {"ok": 1})})
    assert client.submissions(NVDA_CIK) == {"ok": 1}
    _, kwargs = session.calls[0]
    assert kwargs["headers"]["User-Agent"] == TEST_UA
    assert kwargs["allow_redirects"] is False
    assert kwargs["timeout"] == 15


def test_retries_on_429_then_succeeds(fake_time):
    client, session = client_for({URL: [FakeResponse(429), FakeResponse(503), FakeResponse(200, {"ok": 1})]})
    assert client.submissions(NVDA_CIK) == {"ok": 1}
    assert len(session.calls) == 3
    assert any(s >= 0.5 for s in fake_time.sleeps)


def test_retries_on_connection_error(fake_time):
    client, session = client_for({URL: [requests.ConnectionError("boom"), FakeResponse(200, {"ok": 1})]})
    assert client.submissions(NVDA_CIK) == {"ok": 1}
    assert len(session.calls) == 2


def test_gives_up_after_max_retries(fake_time):
    client, session = client_for({URL: FakeResponse(429)}, max_retries=3)
    with pytest.raises(SecError) as exc:
        client.submissions(NVDA_CIK)
    assert len(session.calls) == 4
    assert any("֐" <= ch <= "׿" for ch in exc.value.message_he)


def test_gives_up_on_persistent_connection_error(fake_time):
    client, session = client_for({URL: requests.Timeout("slow")}, max_retries=2)
    with pytest.raises(SecError):
        client.submissions(NVDA_CIK)
    assert len(session.calls) == 3


@pytest.mark.parametrize("status", [400, 403, 404])
def test_no_retry_on_client_errors(fake_time, status):
    client, session = client_for({URL: FakeResponse(status)})
    with pytest.raises(SecError):
        client.submissions(NVDA_CIK)
    assert len(session.calls) == 1


def test_invalid_json_raises_sec_error(fake_time):
    client, _ = client_for({URL: FakeResponse(200, None)})
    with pytest.raises(SecError):
        client.submissions(NVDA_CIK)


def test_rate_limiter_spaces_requests(fake_time):
    client, session = client_for({URL: FakeResponse(200, {})}, min_interval=0.11)
    start = fake_time.now
    for _ in range(5):
        client.submissions(NVDA_CIK)
    assert fake_time.now - start == pytest.approx(0.11 * 4)
    assert len(session.calls) == 5


def test_rate_limiter_is_thread_safe(fake_time):
    client, session = client_for({URL: FakeResponse(200, {})}, min_interval=0.11)
    threads = [threading.Thread(target=client.submissions, args=(NVDA_CIK,)) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(session.calls) == 6
    assert sum(fake_time.sleeps) == pytest.approx(0.11 * 5)


@pytest.mark.parametrize("cik", [0, -1, "1045810", None, 10**10, True])
def test_rejects_invalid_cik(fake_time, cik):
    client, session = client_for({})
    with pytest.raises(ValueError):
        client.company_facts(cik)
    assert session.calls == []


def test_only_sec_hosts_allowed(fake_time):
    client, session = client_for({})
    with pytest.raises(SecError):
        client._get_json("https://evil.example.com/x.json")
    with pytest.raises(SecError):
        client._get_json("http://www.sec.gov/files/company_tickers.json")
    assert session.calls == []


def test_url_templates_use_padded_cik(fake_time):
    client, session = client_for({})
    for call in (client.submissions, client.company_facts):
        with pytest.raises(SecError):
            call(320193)
    assert [u for u, _ in session.calls] == [
        "https://data.sec.gov/submissions/CIK0000320193.json",
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json",
    ]


def test_ticker_map_cached_with_ttl(fake_time):
    from tests.conftest import TICKERS
    client, session = client_for({sec_client.TICKERS_URL: FakeResponse(200, TICKERS)})
    mapping = client.ticker_map()
    assert mapping["NVDA"] == {"cik": NVDA_CIK, "title": "NVIDIA CORP"}
    client.ticker_map()
    assert len(session.calls) == 1
    fake_time.now += 24 * 3600 + 1
    client.ticker_map()
    assert len(session.calls) == 2


def test_resolve_ticker_found(nvda_client):
    assert resolve_ticker(nvda_client, "nvda") == (NVDA_CIK, "NVIDIA CORP")


def test_resolve_ticker_accepts_dot_class_spelling(nvda_client):
    assert resolve_ticker(nvda_client, "BRK.B")[0] == 1067983


def test_unknown_ticker_gives_suggestions(nvda_client):
    with pytest.raises(TickerNotFound) as exc:
        resolve_ticker(nvda_client, "NVDX")
    suggestions = exc.value.suggestions
    assert 1 <= len(suggestions) <= 5
    assert suggestions[0] == {"ticker": "NVDA", "title": "NVIDIA CORP"}


def test_unknown_ticker_suggests_by_company_name(nvda_client):
    with pytest.raises(TickerNotFound) as exc:
        resolve_ticker(nvda_client, "MICROSOF")
    assert "MSFT" in [s["ticker"] for s in exc.value.suggestions]


def test_unknown_ticker_with_no_matches_has_empty_suggestions(nvda_client):
    with pytest.raises(TickerNotFound) as exc:
        resolve_ticker(nvda_client, "ZZZZ9")
    assert exc.value.suggestions == []


# ---------- documents of a filing: the exhibits of a results announcement ----------

FOLDER = "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000088"
ACCN = "0001045810-26-000088"
INDEX_URL = f"{FOLDER}/{ACCN}-index-headers.html"
EXHIBIT = f"{FOLDER}/q3fy27pr.htm"


def index_of(*documents: tuple[str, str]) -> bytes:
    """An index-headers page the way EDGAR writes it: SGML tags escaped inside <PRE>."""
    body = "".join(f"&lt;DOCUMENT&gt;\n&lt;TYPE&gt;{kind}\n&lt;SEQUENCE&gt;1\n&lt;FILENAME&gt;{name}\n"
                   f"&lt;DESCRIPTION&gt;x\n&lt;/DOCUMENT&gt;\n" for kind, name in documents)
    return f"<HTML><BODY><PRE>&lt;SEC-HEADER&gt;\n&lt;TYPE&gt;8-K\n&lt;/SEC-HEADER&gt;\n{body}</PRE></BODY></HTML>".encode()


def test_results_exhibits_are_the_ex_99_html_documents(fake_time):
    index = index_of(("8-K", "nvda-20261117.htm"), ("EX-99.2", "q3fy27cfocommentary.htm"), ("EX-99.1", "q3fy27pr.htm"),
                     ("EX-101.SCH", "nvda-20261117.xsd"), ("GRAPHIC", "image.jpg"), ("ex-99.3", "supplemental.html"),
                     ("EX-99.4", "deck.pdf"), ("EX-10.1", "contract.htm"))
    client, session = client_for({INDEX_URL: FakeResponse(200, content=index)})
    assert client.results_exhibits(NVDA_CIK, ACCN) == [
        {"type": "EX-99.1", "url": EXHIBIT}, {"type": "EX-99.2", "url": f"{FOLDER}/q3fy27cfocommentary.htm"},
        {"type": "EX-99.3", "url": f"{FOLDER}/supplemental.html"},
    ]
    assert [url for url, _ in session.calls] == [INDEX_URL]


def test_real_index_of_the_nvidia_announcement(fake_time, nvda_announced):
    client, _ = client_for({INDEX_URL: FakeResponse(200, content=nvda_announced["index_headers"].encode())})
    exhibits = client.results_exhibits(NVDA_CIK, ACCN)
    assert [e["type"] for e in exhibits] == ["EX-99.1", "EX-99.2", "EX-99.3"] and exhibits[0]["url"] == EXHIBIT


@pytest.mark.parametrize("name", [
    "../../../../cgi-bin/browse-edgar.htm", "..%2F..%2Fx.htm", "/etc/passwd.htm", "https://evil.example/x.htm",
    "//evil.example/x.htm", "x.htm?redirect=https://evil.example", "x.htm#frag", "a/b.htm", "a\\b.htm", ".hidden.htm",
    "x..htm", "x.htm.", "x.php", "x", "é.htm", "x%00.htm", "@evil.example.htm", "x.htm:8080", "-.htm", "x." + "a" * 200 + ".htm",
])
def test_an_exhibit_name_that_is_not_a_plain_file_name_is_never_requested(fake_time, name):
    client, session = client_for({INDEX_URL: FakeResponse(200, content=index_of(("EX-99.1", name), ("EX-99.2", "ok.htm")))})
    assert client.results_exhibits(NVDA_CIK, ACCN) == [{"type": "EX-99.2", "url": f"{FOLDER}/ok.htm"}]
    assert [url for url, _ in session.calls] == [INDEX_URL]


def test_exhibit_list_is_capped_and_has_no_duplicates(fake_time):
    documents = [("EX-99.1", "same.htm")] * 3 + [(f"EX-99.{n}", f"doc{n}.htm") for n in range(2, 30)]
    client, _ = client_for({INDEX_URL: FakeResponse(200, content=index_of(*documents))})
    exhibits = client.results_exhibits(NVDA_CIK, ACCN)
    assert len(exhibits) == sec_client.MAX_EXHIBITS and len({e["url"] for e in exhibits}) == len(exhibits)
    assert all(e["url"].startswith(FOLDER + "/") for e in exhibits)


@pytest.mark.parametrize("cik,accession", [
    (NVDA_CIK, "0001045810-26-00008"), (NVDA_CIK, "0001045810/26/000088"), (NVDA_CIK, "../0001045810-26-000088"),
    (NVDA_CIK, "0001045810-26-000088/../../x"), (NVDA_CIK, None), (NVDA_CIK, 104581026000088), (NVDA_CIK, ""),
    (0, ACCN), (-1, ACCN), ("1045810", ACCN), (True, ACCN), (10**10, ACCN),
    (NVDA_CIK, "٠٠٠١٠٤٥٨١٠-٢٦-٠٠٠٠٨٨"),             # digits, but not the plain ones
])
def test_exhibits_reject_a_malformed_cik_or_accession(fake_time, cik, accession):
    client, session = client_for({})
    with pytest.raises(ValueError):
        client.results_exhibits(cik, accession)
    assert session.calls == []


@pytest.mark.parametrize("url", [
    "https://evil.example/Archives/edgar/data/1045810/000104581026000088/q3fy27pr.htm",
    "https://www.sec.gov.evil.example/Archives/edgar/data/1045810/000104581026000088/q3fy27pr.htm",
    "https://www.sec.gov@evil.example/Archives/edgar/data/1045810/000104581026000088/q3fy27pr.htm",
    "https://evil.example\\@www.sec.gov/Archives/edgar/data/1045810/000104581026000088/q3fy27pr.htm",
    "https://www.sec.gov:8443/Archives/edgar/data/1045810/000104581026000088/q3fy27pr.htm",
    "http://www.sec.gov/Archives/edgar/data/1045810/000104581026000088/q3fy27pr.htm",
    "https://data.sec.gov/Archives/edgar/data/1045810/000104581026000088/q3fy27pr.htm",
    "https://WWW.SEC.GOV/Archives/edgar/data/1045810/000104581026000088/q3fy27pr.htm",
    "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000088/../../../../cgi-bin/x.htm",
    "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000088/sub/q3fy27pr.htm",
    "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000088/q3fy27pr.htm?x=1",
    "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000088/q3fy27pr.htm#x",
    "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000088/q3fy27pr.htm\n",
    "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000088/q3fy27pr.pdf",
    "https://www.sec.gov/Archives/edgar/data/1045810/0001045810-26-000088/q3fy27pr.htm",
    "https://www.sec.gov/Archives/edgar/data/abc/000104581026000088/q3fy27pr.htm",
    "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany", "https://www.sec.gov/files/company_tickers.json",
    "https://www.sec.gov/Archives/edgar/data/1045810/٠٠٠١٠٤٥٨١٠٢٦٠٠٠٠٨٨/q3fy27pr.htm",
    "file:///etc/passwd", "", None, 5,
])
def test_only_a_document_inside_a_filing_folder_on_sec_gov_is_fetched(fake_time, url):
    client, session = client_for({})
    with pytest.raises(SecError):
        client.filing_document(url)
    assert session.calls == []


def test_filing_document_is_fetched_without_redirects_and_streamed(fake_time):
    client, session = client_for({EXHIBIT: FakeResponse(200, content=b"<html>ok</html>")})
    assert client.filing_document(EXHIBIT) == "<html>ok</html>"
    _, kwargs = session.calls[0]
    assert kwargs["allow_redirects"] is False and kwargs["stream"] is True
    assert kwargs["headers"]["User-Agent"] == TEST_UA and kwargs["timeout"] == 15
    assert session.routes[EXHIBIT][0].closed is True


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_is_an_error_not_a_destination(fake_time, status):
    response = FakeResponse(status, headers={"Location": "https://evil.example/x.htm"})
    client, session = client_for({EXHIBIT: response})
    with pytest.raises(SecError) as exc:
        client.filing_document(EXHIBIT)
    assert exc.value.status == status and [url for url, _ in session.calls] == [EXHIBIT]


def test_a_document_over_the_size_limit_is_refused_not_truncated(fake_time, monkeypatch):
    monkeypatch.setattr(sec_client, "MAX_DOCUMENT_BYTES", 1000)
    declared = FakeResponse(200, headers={"Content-Length": "5000"}, content=b"x")
    client, _ = client_for({EXHIBIT: declared})
    with pytest.raises(SecError):
        client.filing_document(EXHIBIT)
    lying = FakeResponse(200, headers={"Content-Length": "10"}, content=b"x" * 1001)
    client, _ = client_for({EXHIBIT: lying})
    with pytest.raises(SecError):
        client.filing_document(EXHIBIT)
    client, _ = client_for({EXHIBIT: FakeResponse(200, content=b"x" * 1000)})
    assert len(client.filing_document(EXHIBIT)) == 1000


def test_a_download_that_never_ends_is_cut_off(fake_time, monkeypatch):
    class Drip(FakeResponse):
        def iter_content(self, chunk_size=65536):
            while True:
                fake_time.now += 10
                yield b"x"

    client, _ = client_for({EXHIBIT: Drip(200)}, max_retries=0)
    with pytest.raises(SecError):
        client.filing_document(EXHIBIT)


def test_filing_document_retries_and_reports_errors(fake_time):
    client, session = client_for({EXHIBIT: [FakeResponse(503), requests.ConnectionError("x"), FakeResponse(200, content=b"ok")]})
    assert client.filing_document(EXHIBIT) == "ok" and len(session.calls) == 3
    client, _ = client_for({})
    with pytest.raises(SecError) as exc:
        client.filing_document(EXHIBIT)
    assert exc.value.status == 404


def test_filing_document_decodes_old_windows_encoded_filings(fake_time):
    client, _ = client_for({EXHIBIT: FakeResponse(200, content="Net income — $5 ’".encode("cp1252"))})
    assert client.filing_document(EXHIBIT) == "Net income — $5 ’"
    client, _ = client_for({EXHIBIT: FakeResponse(200, content="Net income — $5".encode("utf-8"))})
    assert client.filing_document(EXHIBIT) == "Net income — $5"


def test_filing_documents_are_cached_on_disk(fake_time, tmp_path):
    clock = {"now": 1_800_000_000.0}
    session = FakeSession({EXHIBIT: FakeResponse(200, content=b"<p>first</p>")})
    client = SecClient(TEST_UA, session=session, cache_dir=tmp_path, wall_clock=lambda: clock["now"])
    assert client.filing_document(EXHIBIT) == "<p>first</p>"
    session.routes[EXHIBIT] = [FakeResponse(200, content=b"<p>second</p>")]
    clock["now"] += 29 * 24 * 3600
    assert client.filing_document(EXHIBIT) == "<p>first</p>" and len(session.calls) == 1
    clock["now"] += 2 * 24 * 3600
    assert client.filing_document(EXHIBIT) == "<p>second</p>" and len(session.calls) == 2


def test_a_cached_document_of_the_wrong_shape_is_fetched_again(fake_time, tmp_path):
    from backend.cache import JsonDiskCache

    JsonDiskCache(tmp_path).write(EXHIBIT, {"not": "text"})
    session = FakeSession({EXHIBIT: FakeResponse(200, content=b"real")})
    client = SecClient(TEST_UA, session=session, cache_dir=tmp_path)
    assert client.filing_document(EXHIBIT) == "real" and len(session.calls) == 1
