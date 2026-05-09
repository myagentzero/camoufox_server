"""Camoufox Browser Server.

An all-in-one FastAPI server that launches a local Camoufox browser and
implements the ComputerUse sidecar API from the Rust BrowserTool client.

Usage:
    test/bin/python server.py
    test/bin/python server.py --port 8787 --headless
"""

import argparse
import asyncio
import base64
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional, Union

import uvicorn
from camoufox.async_api import AsyncNewBrowser
from fastapi import FastAPI
from playwright.async_api import async_playwright, Browser, BrowserContext, Page
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("camoufox-server")

COMPUTER_USE_ONLY = {
    "mouse_move", "mouse_click", "mouse_drag",
    "key_type", "key_press", "screen_capture",
}

SUPPORTED_ACTIONS = {
    "open", "snapshot", "click", "fill", "type", "get_text",
    "get_title", "get_url", "screenshot", "wait", "press",
    "hover", "scroll", "is_visible", "close", "find",
} | COMPUTER_USE_ONLY


# ── Models ───────────────────────────────────────────────────────

class ActionRequest(BaseModel):
    action: str
    params: dict[str, Any] = {}
    policy: dict[str, Any] = {}
    metadata: dict[str, Any] = {}


class ActionResponse(BaseModel):
    success: bool
    data: Optional[dict[str, Any]] = None
    error: Optional[str] = None


# ── Selector Parsing ─────────────────────────────────────────────

def css_attr_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def xpath_literal(s: str) -> str:
    if '"' not in s:
        return f'"{s}"'
    if "'" not in s:
        return f"'{s}'"
    parts = []
    for i, segment in enumerate(s.split('"')):
        if segment:
            parts.append(f'"{segment}"')
        if i < s.count('"'):
            parts.append("'\"'")
    return f"concat({','.join(parts)})" if parts else '""'


def xpath_contains_text(text: str) -> str:
    return f"//*[contains(normalize-space(.), {xpath_literal(text)})]"


def parse_selector(selector: str) -> tuple[str, str]:
    """Return (strategy, resolved) where strategy is 'css' or 'xpath'."""
    trimmed = selector.strip()

    if trimmed.startswith("text="):
        return ("xpath", xpath_contains_text(trimmed[5:]))

    if trimmed.startswith("label="):
        query = trimmed[6:]
        lit = xpath_literal(query)
        xpath = (
            f"(//label[contains(normalize-space(.), {lit})]"
            f"/following::*[self::input or self::textarea or self::select][1]"
            f" | //*[@aria-label and contains(normalize-space(@aria-label), {lit})]"
            f" | //label[contains(normalize-space(.), {lit})])"
        )
        return ("xpath", xpath)

    if trimmed.startswith("@"):
        escaped = css_attr_escape(trimmed)
        return ("css", f'[data-zc-ref="{escaped}"]')

    return ("css", trimmed)


def selector_for_find(by: str, value: str) -> str:
    escaped = css_attr_escape(value)
    match by:
        case "role":
            return f'[role="{escaped}"]'
        case "label":
            return f"label={value}"
        case "placeholder":
            return f'[placeholder="{escaped}"]'
        case "testid":
            return f'[data-testid="{escaped}"]'
        case _:
            return f"text={value}"


def find_element(page: Page, selector: str):
    """Return a Playwright Locator for the given selector string."""
    strategy, resolved = parse_selector(selector)
    if strategy == "xpath":
        return page.locator(f"xpath={resolved}").first
    return page.locator(resolved).first


# ── Snapshot JavaScript ──────────────────────────────────────────

def build_snapshot_js(
    interactive_only: bool = True,
    compact: bool = True,
    depth: Optional[int] = None,
) -> str:
    io = "true" if interactive_only else "false"
    cp = "true" if compact else "false"
    dp = str(depth) if depth is not None else "null"

    return f"""(() => {{
  const interactiveOnly = {io};
  const compact = {cp};
  const maxDepth = {dp};
  const nodes = [];
  const root = document.body || document.documentElement;
  let counter = 0;

  const isVisible = (el) => {{
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity || 1) === 0) {{
      return false;
    }}
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }};

  const isInteractive = (el) => {{
    if (el.matches('a,button,input,select,textarea,summary,[role],*[tabindex]')) return true;
    return typeof el.onclick === 'function';
  }};

  const describe = (el, depth) => {{
    const interactive = isInteractive(el);
    const text = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 140);
    if (interactiveOnly && !interactive) return;
    if (compact && !interactive && !text) return;

    const ref = '@e' + (++counter);
    el.setAttribute('data-zc-ref', ref);
    nodes.push({{
      ref,
      depth,
      tag: el.tagName.toLowerCase(),
      id: el.id || null,
      role: el.getAttribute('role'),
      text,
      interactive,
    }});
  }};

  const walk = (el, depth) => {{
    if (!(el instanceof Element)) return;
    if (maxDepth !== null && depth > maxDepth) return;
    if (isVisible(el)) {{
      describe(el, depth);
    }}
    for (const child of el.children) {{
      walk(child, depth + 1);
      if (nodes.length >= 400) return;
    }}
  }};

  if (root) walk(root, 0);

  return {{
    title: document.title,
    url: window.location.href,
    count: nodes.length,
    nodes,
  }};
}})();"""


# ── Browser Session ──────────────────────────────────────────────

class BrowserSession:
    def __init__(self, *, headless: bool = True, **camoufox_kwargs: Any):
        self._headless = headless
        self._camoufox_kwargs = camoufox_kwargs
        self._pw = None
        self._browser: Optional[Union[Browser, BrowserContext]] = None
        self._page: Optional[Page] = None
        self._lock = asyncio.Lock()

    async def start(self):
        """Launch the Camoufox browser locally."""
        logger.info("Launching Camoufox (headless=%s) ...", self._headless)
        self._pw = await async_playwright().start()
        self._browser = await AsyncNewBrowser(
            self._pw,
            headless=self._headless,
            **self._camoufox_kwargs,
        )
        if isinstance(self._browser, BrowserContext):
            # persistent_context mode returns a BrowserContext directly
            pages = self._browser.pages
            self._page = pages[0] if pages else await self._browser.new_page()
        else:
            self._page = await self._browser.new_page()
        logger.info("Camoufox browser ready.")

    async def _restart(self):
        """Tear down and relaunch the browser."""
        logger.info("Restarting browser ...")
        await self.shutdown()
        await self.start()

    async def _ensure_page_unlocked(self) -> Page:
        if self._page is not None:
            try:
                await self._page.evaluate("1")
                return self._page
            except Exception:
                pass
        await self._restart()
        return self._page

    async def ensure_page(self) -> Page:
        async with self._lock:
            return await self._ensure_page_unlocked()

    async def _close_page_unlocked(self):
        if self._page:
            try:
                await self._page.close()
            except Exception:
                pass
            self._page = None

    async def close_page(self):
        async with self._lock:
            await self._close_page_unlocked()

    async def new_page(self) -> Page:
        async with self._lock:
            if self._browser:
                if isinstance(self._browser, BrowserContext):
                    self._page = await self._browser.new_page()
                else:
                    self._page = await self._browser.new_page()
                return self._page
            await self._restart()
            return self._page

    async def shutdown(self):
        for obj in (self._page, self._browser):
            if obj:
                try:
                    await obj.close()
                except Exception:
                    pass
        self._page = None
        self._browser = None
        if self._pw:
            try:
                await self._pw.stop()
            except Exception:
                pass
            self._pw = None

    @property
    def running(self) -> bool:
        if self._browser is None:
            return False
        if isinstance(self._browser, BrowserContext):
            return True
        try:
            return bool(self._browser.is_connected)
        except Exception:
            return self._browser is not None


# ── Action Handlers ──────────────────────────────────────────────

async def handle_action(
    session: BrowserSession, action: str, params: dict[str, Any]
) -> ActionResponse:
    if action not in SUPPORTED_ACTIONS:
        return ActionResponse(success=False, error=f"Unknown action: {action}")

    if action in COMPUTER_USE_ONLY:
        return ActionResponse(
            success=False,
            error=f"Action '{action}' requires a computer_use backend "
                  "and is not supported by this Playwright bridge",
        )

    async with session._lock:
        page = await session._ensure_page_unlocked()

        match action:
            case "open":
                return await _action_open(page, params)
            case "snapshot":
                return await _action_snapshot(page, params)
            case "click":
                return await _action_click(page, params)
            case "fill":
                return await _action_fill(page, params)
            case "type":
                return await _action_type(page, params)
            case "get_text":
                return await _action_get_text(page, params)
            case "get_title":
                return await _action_get_title(page)
            case "get_url":
                return await _action_get_url(page)
            case "screenshot":
                return await _action_screenshot(page, params)
            case "wait":
                return await _action_wait(page, params)
            case "press":
                return await _action_press(page, params)
            case "hover":
                return await _action_hover(page, params)
            case "scroll":
                return await _action_scroll(page, params)
            case "is_visible":
                return await _action_is_visible(page, params)
            case "close":
                await session._close_page_unlocked()
                return ActionResponse(success=True, data={"action": "close", "closed": True})
            case "find":
                return await _action_find(page, params)

    return ActionResponse(success=False, error=f"Unhandled action: {action}")


async def _action_open(page: Page, params: dict) -> ActionResponse:
    url = params.get("url")
    if not url:
        return ActionResponse(success=False, error="Missing 'url' for open action")
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
    except Exception as exc:
        if "NS_BINDING_ABORTED" in str(exc):
            # Firefox aborts navigation when the page triggers a redirect.
            # Wait briefly, then check if we landed somewhere valid.
            await asyncio.sleep(0.5)
            if page.url and page.url != "about:blank":
                logger.info("NS_BINDING_ABORTED on %s — page landed at %s", url, page.url)
            else:
                # Retry once
                logger.info("NS_BINDING_ABORTED on %s — retrying ...", url)
                await page.goto(url, wait_until="commit", timeout=30000)
        else:
            raise
    return ActionResponse(success=True, data={"action": "open", "url": page.url})


async def _action_snapshot(page: Page, params: dict) -> ActionResponse:
    interactive_only = params.get("interactive_only", True)
    compact = params.get("compact", True)
    depth = params.get("depth")
    js = build_snapshot_js(interactive_only, compact, depth)
    result = await page.evaluate(js)
    return ActionResponse(success=True, data=result)


async def _action_click(page: Page, params: dict) -> ActionResponse:
    selector = params.get("selector")
    if not selector:
        return ActionResponse(success=False, error="Missing 'selector' for click")
    await find_element(page, selector).click()
    return ActionResponse(success=True, data={"action": "click", "selector": selector})


async def _action_fill(page: Page, params: dict) -> ActionResponse:
    selector = params.get("selector")
    value = params.get("value")
    if not selector:
        return ActionResponse(success=False, error="Missing 'selector' for fill")
    if value is None:
        return ActionResponse(success=False, error="Missing 'value' for fill")
    await find_element(page, selector).fill(value)
    return ActionResponse(
        success=True, data={"action": "fill", "selector": selector}
    )


async def _action_type(page: Page, params: dict) -> ActionResponse:
    selector = params.get("selector")
    text = params.get("text")
    if not selector:
        return ActionResponse(success=False, error="Missing 'selector' for type")
    if not text:
        return ActionResponse(success=False, error="Missing 'text' for type")
    await find_element(page, selector).press_sequentially(text)
    return ActionResponse(
        success=True,
        data={"action": "type", "selector": selector, "typed": len(text)},
    )


async def _action_get_text(page: Page, params: dict) -> ActionResponse:
    selector = params.get("selector", "body")
    text = await find_element(page, selector).inner_text()
    return ActionResponse(
        success=True,
        data={"action": "get_text", "selector": selector, "text": text},
    )


async def _action_get_title(page: Page) -> ActionResponse:
    title = await page.title()
    return ActionResponse(success=True, data={"action": "get_title", "title": title})


async def _action_get_url(page: Page) -> ActionResponse:
    return ActionResponse(success=True, data={"action": "get_url", "url": page.url})


async def _action_screenshot(page: Page, params: dict) -> ActionResponse:
    path = params.get("path")
    full_page = params.get("full_page", False)
    png = await page.screenshot(full_page=full_page)
    data: dict[str, Any] = {
        "action": "screenshot",
        "full_page": full_page,
        "bytes": len(png),
    }
    if path:
        Path(path).write_bytes(png)
        data["path"] = path
    else:
        data["png_base64"] = base64.b64encode(png).decode()
    return ActionResponse(success=True, data=data)


async def _action_wait(page: Page, params: dict) -> ActionResponse:
    selector = params.get("selector")
    ms = params.get("ms")
    text = params.get("text")

    if selector:
        await find_element(page, selector).wait_for(state="visible", timeout=30000)
        return ActionResponse(
            success=True, data={"action": "wait", "selector": selector}
        )
    if ms is not None:
        await asyncio.sleep(ms / 1000.0)
        return ActionResponse(success=True, data={"action": "wait", "ms": ms})
    if text:
        xpath = xpath_contains_text(text)
        await page.locator(f"xpath={xpath}").first.wait_for(timeout=30000)
        return ActionResponse(success=True, data={"action": "wait", "text": text})

    await asyncio.sleep(0.25)
    return ActionResponse(success=True, data={"action": "wait", "ms": 250})


async def _action_press(page: Page, params: dict) -> ActionResponse:
    key = params.get("key")
    if not key:
        return ActionResponse(success=False, error="Missing 'key' for press")
    await page.keyboard.press(key)
    return ActionResponse(success=True, data={"action": "press", "key": key})


async def _action_hover(page: Page, params: dict) -> ActionResponse:
    selector = params.get("selector")
    if not selector:
        return ActionResponse(success=False, error="Missing 'selector' for hover")
    await find_element(page, selector).hover()
    return ActionResponse(
        success=True, data={"action": "hover", "selector": selector}
    )


async def _action_scroll(page: Page, params: dict) -> ActionResponse:
    direction = params.get("direction")
    if not direction:
        return ActionResponse(success=False, error="Missing 'direction' for scroll")
    pixels = params.get("pixels", 600)
    match direction:
        case "up":
            dx, dy = 0, -pixels
        case "down":
            dx, dy = 0, pixels
        case "left":
            dx, dy = -pixels, 0
        case "right":
            dx, dy = pixels, 0
        case _:
            return ActionResponse(
                success=False,
                error=f"Unsupported scroll direction '{direction}'. "
                      "Use up/down/left/right",
            )
    position = await page.evaluate(
        f"() => {{ window.scrollBy({dx}, {dy}); "
        f"return {{ x: window.scrollX, y: window.scrollY }}; }}"
    )
    return ActionResponse(
        success=True, data={"action": "scroll", "position": position}
    )


async def _action_is_visible(page: Page, params: dict) -> ActionResponse:
    selector = params.get("selector")
    if not selector:
        return ActionResponse(success=False, error="Missing 'selector' for is_visible")
    visible = await find_element(page, selector).is_visible()
    return ActionResponse(
        success=True,
        data={"action": "is_visible", "selector": selector, "visible": visible},
    )


async def _action_find(page: Page, params: dict) -> ActionResponse:
    by = params.get("by")
    value = params.get("value")
    find_action = params.get("find_action") or params.get("action")
    fill_value = params.get("fill_value")

    if not by:
        return ActionResponse(success=False, error="Missing 'by' for find")
    if not value:
        return ActionResponse(success=False, error="Missing 'value' for find")
    if not find_action:
        return ActionResponse(success=False, error="Missing 'find_action' for find")

    selector = selector_for_find(by, value)
    locator = find_element(page, selector)

    match find_action:
        case "click":
            await locator.click()
            payload = {"result": "clicked"}
        case "fill":
            if fill_value is None:
                return ActionResponse(
                    success=False, error="find_action='fill' requires fill_value"
                )
            await locator.fill(fill_value)
            payload = {"result": "filled", "typed": len(fill_value)}
        case "text":
            text = await locator.inner_text()
            payload = {"result": "text", "text": text}
        case "hover":
            await locator.hover()
            payload = {"result": "hovered"}
        case "check":
            checked_before = await locator.is_checked()
            if not checked_before:
                await locator.click()
            checked_after = await locator.is_checked()
            payload = {
                "result": "checked",
                "checked_before": checked_before,
                "checked_after": checked_after,
            }
        case _:
            return ActionResponse(
                success=False,
                error=f"Unsupported find_action '{find_action}'. "
                      "Use click/fill/text/hover/check",
            )

    return ActionResponse(
        success=True,
        data={
            "action": "find",
            "by": by,
            "value": value,
            "selector": selector,
            "data": payload,
        },
    )


# ── App ──────────────────────────────────────────────────────────

session: BrowserSession


def create_app(*, headless: bool = True, **camoufox_kwargs: Any) -> FastAPI:
    global session
    session = BrowserSession(headless=headless, **camoufox_kwargs)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await session.start()
        yield
        await session.shutdown()

    app = FastAPI(title="Camoufox Browser Server", lifespan=lifespan)

    @app.post("/v1/actions")
    async def actions(request: ActionRequest) -> ActionResponse:
        try:
            return await handle_action(session, request.action, request.params)
        except Exception as exc:
            logger.exception("Action '%s' failed", request.action)
            return ActionResponse(success=False, error=str(exc))

    @app.get("/health")
    async def health():
        return {"status": "ok", "running": session.running}

    return app


# ── Entry Point ──────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Camoufox Browser Server")
    parser.add_argument(
        "--port", type=int, default=8787,
        help="Port to listen on (default: 8787)",
    )
    parser.add_argument(
        "--host", default="0.0.0.0",
        help="Host to bind to (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--headless", action="store_true", default=True,
        help="Run browser in headless mode (default)",
    )
    parser.add_argument(
        "--no-headless", dest="headless", action="store_false",
        help="Run browser in headed mode (visible window)",
    )
    args = parser.parse_args()

    app = create_app(headless=args.headless)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
