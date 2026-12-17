"""Real Chromium (Playwright): the market-reaction block as a person sees it, on a wide screen and on a phone."""
import threading
from datetime import date

import pytest

sync_api = pytest.importorskip("playwright.sync_api", reason="Playwright is not installed")
from werkzeug.serving import make_server  # noqa: E402

from backend import reaction as reaction_module  # noqa: E402
from tests.test_reaction_page import app_of  # noqa: E402


@pytest.fixture(scope="module")
def reaction_url(nvda_facts, nvda_submissions):
    patch = pytest.MonkeyPatch()
    defaults = reaction_module.build_reaction.__defaults__
    patch.setattr(reaction_module.build_reaction, "__defaults__", (defaults[0], date(2026, 12, 17)))
    server = make_server("127.0.0.1", 0, app_of(nvda_submissions, nvda_facts), threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join(timeout=5)
    patch.undo()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            instance = pw.chromium.launch()
        except Exception as exc:  # browser binary missing
            pytest.skip(f"Chromium is not available: {exc}")
        yield instance
        instance.close()


def open_page(browser, url, width, height=900):
    context = browser.new_context(viewport={"width": width, "height": height})
    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url) else route.abort())
    page = context.new_page()
    page.csp_errors = []
    page.on("console", lambda msg: page.csp_errors.append(msg.text) if "Content Security Policy" in msg.text else None)
    page.goto(url + "/summary/NVDA")
    return context, page


def test_the_block_is_read_before_the_conclusions_on_a_wide_screen(browser, reaction_url):
    context, page = open_page(browser, reaction_url, 1440)
    block = page.locator("section#reaction")
    assert block.is_visible() and block.get_attribute("data-status") == "ok"
    assert block.locator("h2").inner_text() == "תגובת השוק"
    assert "המניה ירדה" in block.locator(".say-lead").inner_text()
    box, conclusions = block.bounding_box(), page.locator("section#conclusions").bounding_box()
    head = page.locator("section.summary-head").bounding_box()
    assert head["y"] < box["y"] < conclusions["y"] and box["y"] + box["height"] <= conclusions["y"]
    # the list and the chart stand side by side, the list on the right as the page reads
    before = block.locator("[data-side=before]").bounding_box()
    chart = block.locator("[data-side=chart]").bounding_box()
    assert abs(before["y"] - chart["y"]) < 2 and before["x"] > chart["x"]
    assert page.csp_errors == []
    context.close()


def test_the_chart_is_drawn_and_the_last_point_sits_on_the_marked_day(browser, reaction_url):
    context, page = open_page(browser, reaction_url, 1440)
    svg = page.locator("svg.react-chart")
    box = svg.bounding_box()
    assert box["width"] > 300 and box["height"] > 100
    line = page.locator("svg.react-chart polyline.price-line")
    assert page.evaluate("el => getComputedStyle(el).fill", line.element_handle()) == "none"
    assert page.evaluate("el => el.getTotalLength()", line.element_handle()) > 600
    dot = page.locator("svg.react-chart circle.dot-now").bounding_box()
    mark = page.locator("svg.react-chart line.mark-line").bounding_box()
    assert abs((dot["x"] + dot["width"] / 2) - (mark["x"] + mark["width"] / 2)) < 2
    assert box["x"] <= dot["x"] and dot["x"] + dot["width"] <= box["x"] + box["width"] + 1
    context.close()


def test_numbers_stay_left_to_right_inside_the_hebrew_sentence(browser, reaction_url):
    context, page = open_page(browser, reaction_url, 1440)
    lead = page.locator("section#reaction .say-lead bdi.num")
    assert lead.inner_text() == "10.0%" and lead.get_attribute("dir") == "ltr"
    prices = page.locator("section#reaction .react-prices bdi.num").all_inner_texts()
    assert prices == ["200.00", "25.08.2026", "180.00", "26.08.2026"]
    context.close()


@pytest.mark.parametrize("width", [390, 320, 768])
def test_the_block_fits_narrow_screens_without_sideways_scroll(browser, reaction_url, width):
    context, page = open_page(browser, reaction_url, width, 800)
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    block = page.locator("section#reaction").bounding_box()
    assert block["x"] >= 0 and block["x"] + block["width"] <= width
    if width < 760:
        before = page.locator("section#reaction [data-side=before]").bounding_box()
        chart = page.locator("section#reaction [data-side=chart]").bounding_box()
        assert chart["y"] >= before["y"] + before["height"] - 1          # one column: the chart under the list
        assert chart["x"] >= 0 and chart["x"] + chart["width"] <= width
    for row in page.locator("section#reaction .say-row").all():
        box = row.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= width
    context.close()


def test_the_source_link_opens_the_filing_on_sec_in_a_new_tab(browser, reaction_url):
    context, page = open_page(browser, reaction_url, 1440)
    link = page.locator("section#reaction .react-source a")
    assert link.get_attribute("href").startswith("https://www.sec.gov/Archives/edgar/data/1045810/")
    assert link.get_attribute("target") == "_blank" and "noopener" in link.get_attribute("rel")
    context.close()
