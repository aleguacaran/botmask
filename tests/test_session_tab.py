#!/usr/bin/env python3
"""
Verify the reusable CLI session tab against a live Brave CDP instance.

Covers the behaviour requested for the CLI session model:

  1. the first invocation creates a durable tab marked as the session tab;
  2. a later invocation REUSES that tab, so page state survives between
     commands (the whole point: no more one-call ephemeral tabs);
  3. the tab lives in the persistent profile context, so cookies are real;
  4. exactly one session tab exists no matter how many invocations happen;
  5. the marker survives a navigation.

The CLI is driven through subprocess calls, i.e. the real production path,
with each call standing for one separate CLI invocation.

Run inside the container, with Brave already up:
    docker compose run --rm --entrypoint bash app \
      -c "python tests/test_session_tab.py"
"""
import json
import subprocess
import sys
import uuid

from patchright.sync_api import sync_playwright

from botmask.cli import SESSION_TITLE
from botmask.config import get_cdp_url

passed = 0
failed = 0


def check(label, fn):
    global passed, failed
    try:
        fn()
        print(f"  ✓ {label}")
        passed += 1
    except Exception as e:  # noqa: BLE001
        print(f"  ✗ {label}: {e}")
        failed += 1


def cli(*argv):
    """One CLI invocation; returns the parsed JSON result."""
    out = subprocess.run(
        [sys.executable, "-m", "botmask.cli", *argv],
        capture_output=True,
        text=True,
    )
    if out.returncode != 0:
        raise RuntimeError(f"cli {argv} exited {out.returncode}: {out.stderr[-300:]}")
    return json.loads(out.stdout)


def cdp_ready() -> bool:
    try:
        import urllib.request

        urllib.request.urlopen(f"{get_cdp_url()}/json/version", timeout=2)
        return True
    except Exception:  # noqa: BLE001
        return False


def reset_session_tabs():
    """Drop any session tab from a previous run so the test starts clean."""
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.connect_over_cdp(get_cdp_url())
        closed = 0
        for ctx in browser.contexts:
            for page in list(ctx.pages):
                try:
                    if page.title() == SESSION_TITLE:
                        page.close()
                        closed += 1
                except Exception:  # noqa: BLE001
                    continue
        return closed
    finally:
        pw.stop()


def session_tabs():
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.connect_over_cdp(get_cdp_url())
        found = []
        for ctx in browser.contexts:
            for page in ctx.pages:
                try:
                    if page.title() == SESSION_TITLE:
                        found.append((len(ctx.cookies()), page.url))
                except Exception:  # noqa: BLE001
                    continue
        return found
    finally:
        pw.stop()


# ── 1. first invocation creates and marks the session tab ───────────────────
print("=" * 60)
print("[1/4] session tab creation")
print("=" * 60)

dropped = reset_session_tabs()
print(f"    pre-existing session tabs removed: {dropped}")

MARK = uuid.uuid4().hex


def test_first_invocation_creates_session_tab():
    res = cli("eval", f"window.__probe = '{MARK}'; document.title")
    assert res["status"] == "ok", res
    assert res["result"] == SESSION_TITLE, f"tab not marked: {res['result']}"


check("first invocation marks a session tab", test_first_invocation_creates_session_tab)


# ── 2. a later invocation reuses that same tab ───────────────────────────────
print("=" * 60)
print("[2/4] reuse across invocations (the core requirement)")
print("=" * 60)


def test_state_survives_between_invocations():
    res = cli("eval", "window.__probe")
    assert res["status"] == "ok", res
    assert res["result"] == MARK, (
        f"page state did not survive: got {res['result']!r}, expected {MARK!r}"
    )


check("page state survives a second invocation", test_state_survives_between_invocations)


def test_session_uses_profile_cookies():
    tabs = session_tabs()
    assert tabs, "no session tab found"
    cookies, url = tabs[0]
    assert cookies > 0, f"session tab carries {cookies} cookies — not the profile"


check("session tab runs in the profile context (cookies)", test_session_uses_profile_cookies)


# ── 3. invariants: exactly one session tab, bounded count ────────────────────
print("=" * 60)
print("[3/4] invariants")
print("=" * 60)

for i in range(2):
    cli("eval", "1 + 1")


def test_single_session_tab():
    tabs = session_tabs()
    assert len(tabs) == 1, f"{len(tabs)} session tabs open: {tabs}"


check("exactly one session tab after extra invocations", test_single_session_tab)


# ── 4. marker survives navigation ───────────────────────────────────────────
print("=" * 60)
print("[4/4] marker across navigation")
print("=" * 60)

def test_navigate_succeeds():
    port = get_cdp_url().rsplit(":", 1)[-1]
    res = cli("navigate", f"http://127.0.0.1:{port}/json/version")
    assert res["status"] == "ok", res


check("navigate succeeds", test_navigate_succeeds)


def test_marker_survives_navigation():
    res = cli("eval", "document.title")
    assert res["status"] == "ok", res
    assert res["result"] == SESSION_TITLE, (
        f"marker lost after navigation: {res['result']!r}"
    )


check("session marker survives a navigation", test_marker_survives_navigation)

# ── cleanup ─────────────────────────────────────────────────────────────────
print("=" * 60)
print("cleanup")
print("=" * 60)
closed_now = reset_session_tabs()
print(f"    session tabs closed: {closed_now}")

remaining = session_tabs()
if remaining:
    print(f"    ✗ session tabs still open after cleanup: {remaining}")
    failed += 1
else:
    print("    ✓ no session tab left behind")

print()
print(f"passed: {passed}  failed: {failed}")
sys.exit(1 if failed else 0)