"""Shared local Chromium launcher and origin guard."""

import os
from contextlib import contextmanager
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


@contextmanager
def chromium():
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(
            executable_path=os.environ.get("ACME_CHROMIUM") or None
        )
        try:
            yield browser
        finally:
            browser.close()


@contextmanager
def actor_page(browser, origin, width, height, *, observations=None, **options):
    failures = []
    context = browser.new_context(
        viewport=dict(width=width, height=height), service_workers="block", **options
    )

    def record(key):
        if observations is not None:
            observations[key] += 1

    def page_error(event):
        record("page_errors")
        failures.append(str(event.error))

    def restrict(route):
        url = urlsplit(route.request.url)
        if (url.scheme, url.netloc) == ("http", urlsplit(origin).netloc):
            record("loopback")
            route.continue_()
        else:
            record("external")
            failures.append("external request")
            route.abort()

    try:
        context.route("**/*", restrict)
        context.on("weberror", page_error)
        page = context.new_page()
        page.set_default_timeout(5000)
        page.goto(origin)
        yield page
    finally:
        context.close()
        if failures:
            raise AssertionError(failures)
