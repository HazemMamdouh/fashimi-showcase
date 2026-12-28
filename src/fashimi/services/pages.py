"""The few HTML pages opened from emails. Everything dynamic is escaped."""

from html import escape

from fastapi.responses import HTMLResponse

STYLE = (
    "body{margin:0;min-height:100vh;display:grid;place-items:center;background:#d5e2e8;color:#14213d;"
    "font:17px/1.5 'Archivo',system-ui,sans-serif}main{background:#fff;padding:40px;max-width:380px;margin:20px}"
    "h1{font-size:26px;line-height:1.15;margin:0 0 12px}label{display:block;margin:14px 0 4px;font-size:15px}"
    "input{width:100%;box-sizing:border-box;font:inherit;padding:10px;border:1px solid #8fa3b3}"
    "button{margin-top:20px;font:inherit;font-weight:600;padding:12px 20px;border:0;background:#14213d;color:#fff}"
    ".bad{color:#a3241b}a{color:#1d4ed8}"
)


def page(title: str, body: str, status: int = 200) -> HTMLResponse:
    html = (
        f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'>"
        f"<title>{escape(title)}</title><style>{STYLE}</style><main><h1>{escape(title)}</h1>{body}</main></html>"
    )
    # The URL holds a token: keep it out of Referer headers and caches.
    return HTMLResponse(html, status, {"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})


def message(title: str, text: str, status: int = 200) -> HTMLResponse:
    return page(title, f"<p>{escape(text)}</p><p><a href='/'>Open Fashimi</a></p>", status)


def expired() -> HTMLResponse:
    return message(
        "This link no longer works", "It was already used or has expired. Request a new one in the app.", 400
    )


def form(title: str, action: str, token: str, fields: str, button: str, problem: str = "") -> HTMLResponse:
    warning = f"<p class=bad>{escape(problem)}</p>" if problem else ""
    body = (
        f"{warning}<form method=post action='{action}'><input type=hidden name=token value='{escape(token)}'>"
        f"{fields}<button>{escape(button)}</button></form>"
    )
    return page(title, body, 400 if problem else 200)
