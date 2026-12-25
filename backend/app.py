"""Flask app: Hebrew HTML pages (home, confirm, summary) and a JSON API under /api/."""
import logging
import threading
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, render_template, request
from flask.templating import Environment as FlaskEnvironment
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from backend import filings as f
from backend.accounts import UNSET, setup_accounts
from backend.announced_quarter import build_announced_quarter
from backend.announcement import build_announcement, pending_announcement
from backend.conclusions import build_conclusions
from backend.guidance import build_guidance
from backend.next_report import build_next_report, clean_next_report, turning
from backend.config import (
    ConfigError, get_finnhub_key, get_price_cache_dir, get_sec_cache_dir, get_sec_user_agent, get_tiingo_key, get_trusted_proxies,
)
from backend.news import build_news, build_run_news, unavailable_news
from backend.prices import FinnhubClient, TiingoClient
from backend.niv_method import filing_periods, report_analysis
from backend.ratios import analyze, load_company
from backend.reaction import build_reaction
from backend.short_candidate import (MARKET_LABELS_HE, MARKETS, NEWS_CHOICES, NEWS_LABELS_HE, build_candidate, build_candidate_view,
                                     clean_candidate_view, news_of,
                                     market_of)
from backend.stage_history import build_history
from backend.sec_client import (
    InvalidTicker, SecClient, SecError, TickerNotFound,
)
from backend.valuation import build_valuation
from backend.views import (
    build_announcement_view, build_guidance_view, build_news_view, build_niv_view, build_reaction_view, build_run_news_view,
    build_summary,
    build_valuation_view, filing_header,
)

log = logging.getLogger(__name__)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
EXAMPLE_TICKERS = ("NVDA", "AAPL", "MSFT")

HTTP_ERRORS_HE = {
    404: "הדף הזה לא קיים.",
    405: "הפעולה המבוקשת אינה נתמכת בכתובת זו.",
}
GENERIC_ERROR_HE = "משהו השתבש אצלנו. נסו שוב בעוד כמה דקות."
INVALID_TICKER_HE = "הסימול לא תקין. כותבים אותו באותיות באנגלית ובספרות בלבד."
EMPTY_TICKER_HE = "הקלידו סימול."
NOT_FOUND_TICKER_HE = "לא נמצאה חברה עם הסימול הזה."
NO_FILINGS_HE = "לא נמצאו דוחות תקופתיים (10-Q או 10-K) לחברה הזו."
UPSTREAM_HE = "לא הצלחנו לקבל נתונים מ-SEC כרגע. נסו שוב בעוד כמה דקות."
UPSTREAM_VALUATION_HE = "נתוני התמחור לא זמינים כרגע."
PAGE_TITLES_HE = {
    404: "הדף לא נמצא",
    405: "הפעולה אינה נתמכת",
    502: "לא זמין כרגע",
}

# Scripts are off entirely: the pages use no JavaScript.
CSP = (
    "default-src 'self'; style-src 'self' fonts.googleapis.com; font-src fonts.gstatic.com; "
    "script-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)
# sent only on a page that arrived over https: from then on the browser refuses plain http here
HSTS = "max-age=31536000"
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    # inside the site the browser says which page a click came from (an older browser has no other
    # way to show that a summary was opened from this site); other sites are told nothing
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}


_UNSET: Any = object()


class DataEnvironment(FlaskEnvironment):
    """Templates read plain data, and some of it comes back from a saved row its user may have written.

    `x.name` on a dictionary is its key and nothing else; on a text, a number or a list it is nothing.
    It is never a method of the Python value, so a page cannot print one, memory address included.
    """

    def getattr(self, obj: Any, attribute: str) -> Any:
        if isinstance(obj, dict):
            try:
                return obj[attribute]
            except (KeyError, TypeError):
                return self.undefined(obj=obj, name=attribute)
        if isinstance(obj, (str, bytes, int, float, list, tuple)):
            return self.undefined(obj=obj, name=attribute)
        return super().getattr(obj, attribute)


def _trusted_proxies() -> int:
    try:
        return get_trusted_proxies()
    except ConfigError as exc:
        log.error("TRUSTED_PROXIES is ignored: %s", exc)
        return 0


def create_app(client: SecClient | None = None, finnhub: Any = _UNSET, tiingo: Any = _UNSET,
               supabase: Any = UNSET, session_secret: Any = UNSET, site_url: Any = UNSET,
               trusted_proxies: int | None = None) -> Flask:
    """`finnhub` / `tiingo`: a client, None (not configured), or unset = built from .env on first use.

    `supabase` / `session_secret`: the same for login and saved analyses; without both there is no login.
    `trusted_proxies`: how many reverse proxies stand in front of the server; None = TRUSTED_PROXIES in .env.
    """
    app = Flask(
        __name__,
        template_folder=str(FRONTEND_DIR / "templates"),
        static_folder=str(FRONTEND_DIR / "static"),
    )
    proxies = _trusted_proxies() if trusted_proxies is None else trusted_proxies
    if proxies:
        # the visitor's address (for the sign-in limit) and the https of the connection (for the
        # security headers) come from the proxy, for exactly this many hops and no header more
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxies, x_proto=proxies, x_host=0, x_port=0, x_prefix=0)
    app.json.ensure_ascii = False
    app.json.sort_keys = False
    app.jinja_environment = DataEnvironment
    app.jinja_env.trim_blocks = True
    app.jinja_env.lstrip_blocks = True
    app.jinja_env.filters["turning"] = turning
    # the choice of the market under the cross-check line: the four states of the lesson, and "not known" last
    app.jinja_env.globals["MARKET_CHOICES"] = [(key, MARKET_LABELS_HE[key]) for key in MARKETS + (None,)]
    # the choice under the line of a run: what the reader found in the news of the days of the rise
    app.jinja_env.globals["NEWS_CHOICES"] = [(key, NEWS_LABELS_HE[key]) for key in NEWS_CHOICES + (None,)]
    holder: dict[str, Any] = {}
    lock = threading.Lock()
    accounts = setup_accounts(app, supabase, session_secret, site_url=site_url)

    def get_client() -> SecClient:
        if client is not None:
            return client
        with lock:
            if "client" not in holder:
                holder["client"] = SecClient(get_sec_user_agent(), cache_dir=get_sec_cache_dir())
            return holder["client"]

    def get_price_clients() -> tuple[Any, Any]:
        with lock:
            if "finnhub" not in holder:
                if finnhub is not _UNSET:
                    holder["finnhub"] = finnhub
                else:
                    key = get_finnhub_key()
                    holder["finnhub"] = FinnhubClient(key, cache_dir=get_price_cache_dir()) if key else None
                    if not key:
                        log.warning("FINNHUB_API_KEY is not set; valuation and news will be shown as unavailable")
                if tiingo is not _UNSET:
                    holder["tiingo"] = tiingo
                else:
                    key = get_tiingo_key()
                    holder["tiingo"] = TiingoClient(key, cache_dir=get_price_cache_dir()) if key else None
                    if not key:
                        log.warning("TIINGO_API_KEY is not set; P/E history will be shown as unavailable")
            return holder["finnhub"], holder["tiingo"]

    def valuation_for(loaded: dict[str, Any]) -> dict[str, Any] | None:
        """Never lets a valuation problem take the ratios page down."""
        try:
            fh, ti = get_price_clients()
            return build_valuation(loaded, fh, ti)
        except Exception:  # noqa: BLE001 - logged, the section shows "unavailable"
            log.exception("Valuation failed")
            return None

    def announced_quarter_for(loaded: dict[str, Any]) -> dict[str, Any] | None:
        """The quarter of a pending results announcement, read from the announcement itself.

        None on any doubt or problem: the page then looks exactly as it does without it.
        """
        try:
            announcement = pending_announcement(loaded)
            if announcement is None:
                return None
            fh, _ = get_price_clients()
            return build_announced_quarter(loaded, announcement, get_client(), fh)
        except Exception:  # noqa: BLE001 - logged, the new quarter is simply not shown
            log.exception("Reading the results announcement failed")
            return None

    def history_for(loaded: dict[str, Any], report: f.Filing, periods: dict[str, Any]) -> dict[str, Any]:
        """Where the company stood a year ago; a problem here leaves that stage as not known, it is never guessed."""
        try:
            return build_history(loaded["facts_json"], loaded.get("periodic") or [], report, periods)
        except Exception:  # noqa: BLE001 - logged
            log.exception("Stage history failed")
            return {"origins": {}, "between": None}

    def report_reading_for(loaded: dict[str, Any], filing: dict[str, Any]) -> tuple[dict[str, Any], Any, Any]:
        """View model of the report-reading section, with the results it was built from.

        A problem here never takes the ratios page down. The second and third values are the report
        analysis and the announced quarter that the view shows, or None for a part it does not show.
        """
        announced = announced_quarter_for(loaded)
        try:
            report = f.Filing(**filing)
            periods = filing_periods(loaded["facts_json"], report)
            result = report_analysis(periods, history_for(loaded, report, periods))
        except Exception:  # noqa: BLE001 - logged, the section shows "unavailable"
            log.exception("Report reading failed")
            result = None
        if announced is not None:
            try:
                return build_niv_view(result, announced), result, announced
            except Exception:  # noqa: BLE001 - logged, the section is shown without the new quarter
                log.exception("Showing the announced quarter failed")
        try:
            return build_niv_view(result), result, None
        except Exception:  # noqa: BLE001 - logged, the section shows "unavailable"
            log.exception("Report reading failed")
            return build_niv_view(None), None, None

    def conclusions_for(reading: tuple[dict[str, Any], Any, Any], analysis: dict[str, Any],
                        valuation: dict[str, Any] | None, guidance: dict[str, Any] | None) -> dict[str, Any] | None:
        """The conclusions block; a problem here never takes the page down, the block is simply not shown."""
        try:
            return build_conclusions(*reading, analysis, valuation, guidance=guidance)
        except Exception:  # noqa: BLE001 - logged
            log.exception("Conclusions failed")
            return None

    def news_for(loaded: dict[str, Any], filing: dict[str, Any]) -> dict[str, Any]:
        """The news of the report's period; a problem here never takes the ratios page down."""
        try:
            fh, _ = get_price_clients()
            return build_news(loaded["ticker"], filing, fh)
        except Exception:  # noqa: BLE001 - logged, the section shows "unavailable"
            log.exception("News failed")
            return unavailable_news()

    def announcement_for(loaded: dict[str, Any], filing: dict[str, Any],
                         valuation: dict[str, Any] | None) -> dict[str, Any] | None:
        """Results announced after the last filed report; a problem here never takes the ratios page down."""
        try:
            fh, _ = get_price_clients()
            return build_announcement(loaded, filing, valuation, fh)
        except Exception:  # noqa: BLE001 - logged, the block is simply not shown
            log.exception("Announcement check failed")
            return None

    def reaction_for(loaded: dict[str, Any], filing: dict[str, Any]) -> tuple[dict[str, Any] | None, Any]:
        """How the share price reacted to the newest results, as a view and as the result behind it.

        A problem here never takes the page down: the block is simply not shown.
        """
        try:
            fh, ti = get_price_clients()
            result = build_reaction(loaded, filing, ti, fh)
        except Exception:  # noqa: BLE001 - logged
            log.exception("Reaction failed")
            return None, None
        try:
            return build_reaction_view(result), result
        except Exception:  # noqa: BLE001 - logged
            log.exception("Reaction failed")
            return None, result

    def guidance_for(loaded: dict[str, Any], filing: dict[str, Any], reaction: Any,
                     reading: tuple[dict[str, Any], Any, Any]) -> tuple[dict[str, Any] | None, Any]:
        """The company's revenue guidance for the next quarter, as a view and as the result behind it.

        A problem here never takes the page down: the block is simply not shown.
        """
        try:
            result = build_guidance(loaded, filing, get_client(), reaction, reading[1], reading[2])
            return build_guidance_view(result), result
        except Exception:  # noqa: BLE001 - logged
            log.exception("Guidance failed")
            return None, None

    def candidate_for(reaction: Any, guidance: Any, reading: tuple[dict[str, Any], Any, Any], filing: dict[str, Any],
                      r: dict[str, Any] | None, g: dict[str, Any] | None, market: str | None = None,
                      news: str | None = None) -> dict[str, Any] | None:
        """The line that sets the report against the market reaction; a problem here never takes the page down.

        `r` and `g` are the reaction and guidance blocks as the page shows them: the line is written only
        when it agrees with both, by the same check that a saved analysis goes through. `market` is the
        state of the market the user chose on the page, or None; `news` is what the reader found in the news of a run.
        """
        try:
            view = build_candidate_view(build_candidate(reaction, guidance, g, reading[0], reading[1], reading[2], filing,
                                                        market, news))
            return clean_candidate_view(view, r, g, reading[0])
        except Exception:  # noqa: BLE001 - logged
            log.exception("The cross-check of the report with the reaction failed")
            return None

    def run_news_for(loaded: dict[str, Any], c: dict[str, Any] | None, reaction: Any) -> dict[str, Any] | None:
        """The headlines of the days of a run, only under a line that asks about them; a problem here shows no list."""
        try:
            after = reaction.get("after") if isinstance(reaction, dict) else None
            if not c or c.get("asks_news") is not True or not isinstance(after, dict):
                return None
            fh, _ = get_price_clients()
            return build_run_news_view(build_run_news(loaded["ticker"], after.get("base_day"), after.get("peak_day"), fh))
        except Exception:  # noqa: BLE001 - logged
            log.exception("The headlines of a run failed")
            return None

    def next_report_for(reading: tuple[dict[str, Any], Any, Any], g: dict[str, Any] | None) -> dict[str, Any] | None:
        """What to look for in the next report; a problem here never takes the page down, the card is simply not shown.

        `g` is the guidance block as the page shows it: the line about the guidance is written from it.
        """
        try:
            return clean_next_report(build_next_report(*reading, g), g, reading[0])
        except Exception:  # noqa: BLE001 - logged
            log.exception("The next-report card failed")
            return None

    def is_api() -> bool:
        return request.path.startswith("/api/")

    def error(message: str, status: int, **extra: Any):
        return jsonify({"error": message, **extra}), status

    def home_page(status: int = 200, message: str | None = None, ticker: str = "",
                  suggestions: list[dict[str, Any]] | None = None):
        html = render_template(
            "home.html", message=message, ticker=ticker, suggestions=suggestions or [],
            examples=EXAMPLE_TICKERS, recent=accounts.recent() if accounts else None,
        )
        return html, status

    def error_page(status: int, message: str, **extra: Any):
        title = PAGE_TITLES_HE.get(status, "משהו השתבש")
        return render_template("error.html", status=status, title=title, message=message, **extra), status

    @app.after_request
    def _security_headers(resp):
        for name, value in SECURITY_HEADERS.items():
            resp.headers[name] = value
        if request.is_secure:
            resp.headers["Strict-Transport-Security"] = HSTS
        return resp

    # ---- pages ----

    @app.get("/")
    def home():
        return home_page()

    @app.get("/confirm")
    def confirm():
        raw = request.args.get("ticker", "")
        if not raw.strip():
            return home_page(400, EMPTY_TICKER_HE)
        symbol, cik, title, periodic, _ = f.find_company_filings(get_client(), raw)
        latest, _previous = f.latest_and_previous(periodic)
        return render_template(
            "confirm.html", company=title, ticker=symbol, cik=cik, filing=filing_header(latest.to_dict()),
        )

    @app.get("/summary/<ticker>")
    def summary(ticker: str):
        loaded = load_company(ticker, get_client())
        analysis = analyze(ticker, get_client(), loaded)
        s = build_summary(analysis)
        filing = analysis["latest"]["filing"]
        valuation = valuation_for(loaded)
        v = build_valuation_view(valuation, filing.get("report_date", ""))
        reading = report_reading_for(loaded, filing)
        n = reading[0]
        w = build_news_view(news_for(loaded, filing))
        a = build_announcement_view(announcement_for(loaded, filing, valuation), analysed=n["announced"])
        r, reaction = reaction_for(loaded, filing)
        g, guidance = guidance_for(loaded, filing, reaction, reading)
        # the line about the guidance points at a block that says something (an emphasis, or a range around the
        # reported quarter): it is written only when the page shows one
        emphasised = bool(g and (g.get("flag") or (g.get("year_ago") or {}).get("flag") or g.get("near")))
        views = {"s": s, "v": v, "n": n, "w": w, "a": a, "k": conclusions_for(reading, analysis, valuation, guidance if emphasised else None),
                 "r": r, "g": g,
                 # the state of the market is the user's own choice, one of four words in the address; anything else is "not known"
                 # and so is what the reader found in the news of a run: one of two words, anything else is "not known"
                 "c": candidate_for(reaction, guidance, reading, filing, r, g, market_of(request.args.get("market")),
                                    news_of(request.args.get("news"))),
                 "x": next_report_for(reading, g)}
        save_state = accounts.save(s["ticker"], s["company"], filing, views) if accounts else None
        # the headlines are fetched for the page and are not part of a saved analysis
        return render_template("summary.html", **views, save_state=save_state, h=run_news_for(loaded, views["c"], reaction))

    # ---- JSON API ----

    @app.get("/api/health")
    def health():
        return jsonify({"status": "ok"})

    @app.get("/api/filings/<ticker>")
    def filings(ticker: str):
        symbol, cik, title, periodic, _ = f.find_company_filings(get_client(), ticker)
        latest, previous = f.latest_and_previous(periodic)
        return jsonify({
            "company": title,
            "cik": cik,
            "ticker": symbol,
            "latest": latest.to_dict() if latest else None,
            "previous": previous.to_dict() if previous else None,
        })

    @app.get("/api/ratios/<ticker>")
    def ratios(ticker: str):
        return jsonify(analyze(ticker, get_client()))

    @app.get("/api/valuation/<ticker>")
    def valuation(ticker: str):
        loaded = load_company(ticker, get_client())
        result = valuation_for(loaded)
        if result is None:
            return error(UPSTREAM_VALUATION_HE, 502)
        return jsonify(result)

    # ---- errors: JSON under /api/, Hebrew HTML elsewhere (never internals) ----

    @app.errorhandler(InvalidTicker)
    def _invalid(exc: InvalidTicker):
        if is_api():
            return error(INVALID_TICKER_HE, 400)
        return home_page(400, INVALID_TICKER_HE)

    @app.errorhandler(TickerNotFound)
    def _not_found(exc: TickerNotFound):
        if is_api():
            return error(NOT_FOUND_TICKER_HE, 404, suggestions=exc.suggestions)
        return home_page(404, NOT_FOUND_TICKER_HE, ticker=exc.ticker, suggestions=exc.suggestions)

    @app.errorhandler(f.NoPeriodicFilings)
    def _no_filings(exc: f.NoPeriodicFilings):
        if is_api():
            return error(NO_FILINGS_HE, 404)
        return error_page(404, NO_FILINGS_HE, company=exc.company, ticker=exc.ticker)

    @app.errorhandler(SecError)
    def _upstream(exc: SecError):
        log.warning("SEC request failed (status=%s)", exc.status)
        if is_api():
            return error(UPSTREAM_HE, 502)
        return error_page(502, UPSTREAM_HE)

    @app.errorhandler(ConfigError)
    def _config(exc: ConfigError):
        log.error("Configuration error: %s", exc)
        if is_api():
            return error(GENERIC_ERROR_HE, 500)
        return error_page(500, GENERIC_ERROR_HE)

    @app.errorhandler(HTTPException)
    def _http(exc: HTTPException):
        status = exc.code or 500
        message = HTTP_ERRORS_HE.get(status, GENERIC_ERROR_HE)
        if is_api():
            return error(message, status)
        return error_page(status, message)

    @app.errorhandler(Exception)
    def _unexpected(exc: Exception):
        log.exception("Unhandled error")
        if is_api():
            return error(GENERIC_ERROR_HE, 500)
        return error_page(500, GENERIC_ERROR_HE)

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000, debug=False)
