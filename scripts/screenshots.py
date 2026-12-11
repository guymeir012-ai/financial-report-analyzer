"""Save screenshots of the pages to docs/screenshots/ (offline: NVDA fixtures and stub price providers).

Run from the repo root: python scripts/screenshots.py
Only the login and saved-analyses screens (in-memory Supabase stub): python scripts/screenshots.py account
"""
import json
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import sec_client  # noqa: E402
from backend.app import create_app  # noqa: E402
from backend.sec_client import SecClient  # noqa: E402
from tests.conftest import (  # noqa: E402
    CLOSES, FIXTURES, NVDA_CIK, PEER_METRICS, QUOTE, TEST_UA, TICKERS, FakeResponse, FakeSession,
    StubFinnhub, StubTiingo,
)

OUT = ROOT / "docs" / "screenshots"


def fixture_client() -> SecClient:
    load = lambda name: json.loads((FIXTURES / name).read_text(encoding="utf-8"))  # noqa: E731
    session = FakeSession({
        sec_client.TICKERS_URL: FakeResponse(200, TICKERS),
        sec_client.SUBMISSIONS_URL.format(cik=NVDA_CIK): FakeResponse(200, load("nvda_submissions_min.json")),
        sec_client.COMPANY_FACTS_URL.format(cik=NVDA_CIK): FakeResponse(200, load("nvda_companyfacts_min.json")),
    })
    return SecClient(TEST_UA, session=session, min_interval=0)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    finnhub = StubFinnhub(quote=QUOTE, peers=["AVGO", "AMD", "INTC", "MU", "TXN"], metrics=PEER_METRICS)
    app = create_app(fixture_client(), finnhub=finnhub, tiingo=StubTiingo(CLOSES))
    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            context = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
            # Offline run: only the local server may be reached (web fonts fall back to system fonts).
            context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
            page = context.new_page()

            def shot(path: str, name: str, before=None) -> None:
                page.goto(base + path)
                if before:
                    before()
                page.screenshot(path=str(OUT / name), full_page=True)
                print("saved", OUT / name)

            shot("/", "1-home.png")
            shot("/confirm?ticker=NVDA", "2-confirm.png")
            shot("/summary/NVDA", "3-summary.png")
            shot("/summary/NVDA", "4-summary-source.png",
                 before=lambda: page.click("tr[data-key=roe] td:nth-of-type(1) summary"))
            shot("/confirm?ticker=NVDX", "5-unknown-ticker.png")
            page.goto(base + "/summary/NVDA")
            page.locator("#valuation").screenshot(path=str(OUT / "6-valuation.png"))
            print("saved", OUT / "6-valuation.png")
            page.locator('#valuation [data-kpi="pe"] summary').click()
            page.locator("#valuation").screenshot(path=str(OUT / "7-valuation-source.png"))
            print("saved", OUT / "7-valuation-source.png")
            browser.close()
    finally:
        server.shutdown()


def account_shots() -> None:
    """Login, sign-up, the home page with saved analyses and a saved page, on desktop and on a phone."""
    from tests.conftest import TEST_SECRET, StubSupabase

    OUT.mkdir(parents=True, exist_ok=True)
    news = [{"id": i, "headline": f"NVIDIA headline number {i}", "source": "Yahoo",
             "timestamp": 1787774400 - i * 86400, "url": f"https://finance.yahoo.com/news/nvidia-{i}.html"}
            for i in range(1, 6)]
    finnhub = StubFinnhub(quote=QUOTE, peers=["AVGO", "AMD", "INTC", "MU", "TXN"], metrics=PEER_METRICS, news=news)
    app = create_app(fixture_client(), finnhub=finnhub, tiingo=StubTiingo(CLOSES),
                     supabase=StubSupabase(), session_secret=TEST_SECRET)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, width, height in (("", 1440, 900), ("-phone", 375, 812)):
                context = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=2)
                page = context.new_page()

                def shot(name: str, full: bool = True) -> None:
                    target = OUT / f"{name}{label}.png"
                    page.screenshot(path=str(target), full_page=full)
                    print("saved", target)

                page.goto(base + "/")
                shot("8-home-visitor")
                page.goto(base + "/login")
                page.fill("#email", "dana@example.com")
                page.fill("#password", "not the password")
                page.click("button.account-submit")
                shot("9-login-error")
                page.goto(base + "/signup")
                shot("10-signup")
                page.fill("#email", f"dana{label}@example.com")
                page.fill("#password", "correct horse 1")
                page.fill("#password2", "correct horse 1")
                page.click("button.account-submit")
                page.wait_for_url(base + "/")
                shot("11-home-empty")
                page.goto(base + "/summary/NVDA")
                shot("12-summary-saved", full=False)
                page.goto(base + "/")
                shot("13-home-recent")
                page.click("#recent a.recent-link")
                page.wait_for_url("**/saved/*")
                shot("14-saved", full=False)
                context.close()
            browser.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    account_shots() if sys.argv[1:] == ["account"] else main()
