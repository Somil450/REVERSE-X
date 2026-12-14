"""Sanitization utilities for captured DOM HTML and CSS rendered inside Shadow DOM."""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)

_DROP_CONTAINER_TAGS = frozenset(
    {
        "script",
        "noscript",
        "iframe",
        "frame",
        "frameset",
        "object",
        "applet",
        "style",
        "title",
        "head",
    }
)

_DROP_VOID_TAGS = frozenset({"link", "meta", "base", "embed"})

_URL_ATTRS = frozenset({"href", "src", "action", "formaction", "poster", "data", "xlink:href"})

_DANGEROUS_SCHEME_RE = re.compile(r"^\s*(javascript|vbscript|file|livescript)\s*:", re.IGNORECASE)
_DATA_IMAGE_RE = re.compile(r"^\s*data:image/(png|jpeg|jpg|gif|webp|svg\+xml)[;,]", re.IGNORECASE)
_STYLE_DANGEROUS_RE = re.compile(
    r"(expression\s*\(|javascript\s*:|vbscript\s*:|-moz-binding|behavior\s*:|@import|</\s*style)",
    re.IGNORECASE,
)


def _is_safe_url(value: str) -> bool:
    cleaned = re.sub(r"[\x00-\x20]+", "", value)
    if not cleaned:
        return True
    if _DANGEROUS_SCHEME_RE.match(cleaned):
        return False
    if cleaned.lower().startswith("data:"):
        return bool(_DATA_IMAGE_RE.match(cleaned))
    return True


def sanitize_inline_style(style_text: str) -> str:
    """Strip unsafe expressions and script URLs from inline CSS declarations."""
    if not style_text:
        return ""
    if _STYLE_DANGEROUS_RE.search(style_text):
        return re.sub(_STYLE_DANGEROUS_RE, "/* sanitized */", style_text)
    return style_text


def sanitize_captured_css(raw_css: str, *, max_chars: int = 100_000) -> str:
    """Sanitize extracted CSS rules for safe Shadow DOM injection."""
    if not raw_css:
        return ""
    text = raw_css[:max_chars]
    text = re.sub(
        r"<\s*script[^>]*>.*?<\s*/\s*script\s*>",
        " ",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    text = re.sub(r"</?[a-zA-Z][^>]*>", " ", text)
    text = text.replace("<!--", "").replace("-->", "")
    text = re.sub(
        r"@import\s+(?:url\([^)]*\)|['\"][^'\"]*['\"])[^;]*;?",
        "/* rule blocked */",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"(expression\s*\(|javascript\s*:|vbscript\s*:|-moz-binding\s*:|behavior\s*:)",
        "/* blocked */",
        text,
        flags=re.IGNORECASE,
    )
    # Scope :root, html, body rules so Shadow DOM inherits page typography and palette
    text = re.sub(
        r"(?<![a-zA-Z0-9_-])(?::root|html|body)(?=\s*[,{:\s])",
        ":host, .rx-shadow-body",
        text,
    )
    return text.strip()


class _SanitizingHTMLParser(HTMLParser):
    def __init__(self, *, max_chars: int) -> None:
        super().__init__(convert_charrefs=False)
        self.max_chars = max_chars
        self._parts: list[str] = []
        self._len = 0
        self._skip_stack: list[str] = []
        self._truncated = False

    def _emit(self, chunk: str) -> None:
        if self._truncated:
            return
        if self._len + len(chunk) > self.max_chars:
            self._truncated = True
            return
        self._parts.append(chunk)
        self._len += len(chunk)

    def _format_attrs(self, attrs: list[tuple[str, str | None]]) -> str:
        rendered: list[str] = []
        for raw_name, raw_val in attrs:
            name = (raw_name or "").strip()
            low = name.lower()
            if not low or low.startswith("on") or low in {"srcdoc", "ping", "srcset"}:
                continue
            val = "" if raw_val is None else str(raw_val)
            if low in _URL_ATTRS and not _is_safe_url(val):
                continue
            if low == "style":
                val = sanitize_inline_style(val)
            escaped = html.escape(val, quote=True)
            rendered.append(f'{name}="{escaped}"')
        return (" " + " ".join(rendered)) if rendered else ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        if low in _DROP_CONTAINER_TAGS:
            self._skip_stack.append(low)
            return
        if self._skip_stack or low in _DROP_VOID_TAGS:
            return
        attr_str = self._format_attrs(attrs)
        self._emit(f"<{tag}{attr_str}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        if self._skip_stack or low in _DROP_CONTAINER_TAGS or low in _DROP_VOID_TAGS:
            return
        attr_str = self._format_attrs(attrs)
        self._emit(f"<{tag}{attr_str} />")

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if self._skip_stack:
            if low in _DROP_CONTAINER_TAGS and low in self._skip_stack:
                while self._skip_stack:
                    popped = self._skip_stack.pop()
                    if popped == low:
                        break
            return
        if low in _VOID_TAGS or low in _DROP_VOID_TAGS:
            return
        self._emit(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self._skip_stack:
            return
        self._emit(html.escape(data, quote=False))

    def handle_entityref(self, name: str) -> None:
        if not self._skip_stack:
            self._emit(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if not self._skip_stack:
            self._emit(f"&#{name};")

    def result(self) -> str:
        return "".join(self._parts)


def sanitize_captured_html(raw_html: str, *, max_chars: int = 120_000) -> str:
    """Remove executable scripts, event handlers, and unsafe URLs from captured HTML."""
    if not raw_html:
        return ""
    parser = _SanitizingHTMLParser(max_chars=max_chars)
    parser.feed(raw_html)
    parser.close()
    return parser.result().strip()
