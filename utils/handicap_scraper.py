import math
from contextlib import contextmanager
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


LOGIN_URL = "https://www.handicaps.co.za/login"


class HandicapLookupError(Exception):
    pass


@contextmanager
def handicap_session(username, password):
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.goto(LOGIN_URL, timeout=60000)
                page.locator("#MemNo").fill(username)
                page.locator("#Password").fill(password)
                page.locator("button.dg-login-signup__btn").click()
                try:
                    page.locator("#searchMemberName").wait_for(state="visible", timeout=30000)
                except PlaywrightTimeoutError as exc:
                    raise HandicapLookupError(
                        "Could not log in to HNA. Check your credentials or try again later."
                    ) from exc
                yield page
            finally:
                browser.close()
    except PlaywrightError as exc:
        raise HandicapLookupError(
            "The HNA website could not be reached or its page layout has changed."
        ) from exc


def _search_response(response):
    url = urlsplit(response.url)
    return url.hostname == "www.handicaps.co.za" and url.path.lower() == "/api/member/findpotentialfriends"


def _read_search_response(response):
    if not response.ok:
        raise HandicapLookupError("HNA could not complete the player search.")
    try:
        data = response.json()
    except ValueError as exc:
        raise HandicapLookupError("HNA returned an invalid player search response.") from exc
    if not isinstance(data, dict) or not isinstance(data.get("Records"), list):
        raise HandicapLookupError("HNA returned an invalid player search response.")
    if data.get("IsError"):
        raise HandicapLookupError("HNA reported an error while searching for the player.")
    return data["Records"]


def _wait_for_search(page, action):
    with page.expect_response(_search_response, timeout=30000) as response_info:
        action()
    response = response_info.value
    return _read_search_response(response), response.url


def lookup_handicap(page, membership_number):
    if len(membership_number) < 3:
        raise HandicapLookupError("Membership numbers must contain at least three characters.")
    try:
        search = page.locator("#searchMemberName")
        if search.input_value() == membership_number:
            search.fill("")
            # HNA debounces searches for two seconds and suppresses unchanged values.
            page.wait_for_timeout(2200)
        records, search_url = _wait_for_search(page, lambda: search.fill(membership_number))

        if not records:
            url = urlsplit(search_url)
            params = parse_qsl(url.query, keep_blank_values=True)
            if any(key == "clubId" and value for key, value in params):
                params = [(key, "" if key == "clubId" else value) for key, value in params]
                url = url._replace(query=urlencode(params))
                response = page.context.request.get(urlunsplit(url), timeout=30000)
                records = _read_search_response(response)

        if not records:
            raise HandicapLookupError("No player was found for this membership number.")
        if len(records) != 1:
            raise HandicapLookupError("HNA returned multiple players; the result is ambiguous.")

        result = records[0]
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("Name"), str)
            or "HandicapIndexText" not in result
        ):
            raise HandicapLookupError("HNA returned an invalid player record.")
        name = result["Name"].strip()
        if not name or not isinstance(result.get("HandicapIndexText"), (str, type(None))):
            raise HandicapLookupError("HNA returned an invalid player record.")
        index_text = (result.get("HandicapIndexText") or "Pending").strip()
        if "," in name:
            last, first = name.split(",", 1)
            name = f"{first.strip()} {last.strip()}"
        if index_text.lower() == "pending":
            return name, None
        try:
            index = float(index_text)
        except ValueError as exc:
            raise HandicapLookupError("HNA returned an invalid handicap index.") from exc
        if not math.isfinite(index):
            raise HandicapLookupError("HNA returned an invalid handicap index.")
        return name, index
    except PlaywrightError as exc:
        raise HandicapLookupError(
            "The player search timed out or the HNA page layout has changed."
        ) from exc
