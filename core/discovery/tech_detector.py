"""Evidence-based website technology and framework detector."""

import re
from typing import Any

from core.domain.discovery import FrameworkIndicator


def detect_technologies(
    *,
    html_snippet: str,
    scripts: list[str],
    stylesheets: list[str],
    runtime_markers: dict[str, Any],
) -> list[FrameworkIndicator]:
    """Detect observable frontend technologies with explicit evidence and calibrated confidence."""
    indicators: list[FrameworkIndicator] = []
    scripts_joined = " ".join(scripts).lower()
    styles_joined = " ".join(stylesheets).lower()

    # React
    react_evidence: list[str] = []
    if runtime_markers.get("has_react_root"):
        react_evidence.append(
            "DOM contains React root/fiber marker (__reactContainer / _reactRootContainer)"
        )
    if runtime_markers.get("has_react_devtools"):
        react_evidence.append("window.__REACT_DEVTOOLS_GLOBAL_HOOK__ detected")
    if re.search(
        r"react(-dom)?(\.min)?\.js|/@react-refresh|data-reactroot", scripts_joined + html_snippet
    ):
        react_evidence.append("React script or data-reactroot attribute observed")
    if react_evidence:
        indicators.append(
            FrameworkIndicator(
                name="React",
                category="frontend_framework",
                confidence="high" if len(react_evidence) >= 2 else "medium",
                score=min(1.0, 0.45 * len(react_evidence) + 0.1),
                evidence=react_evidence,
            )
        )

    # Next.js
    next_evidence: list[str] = []
    if runtime_markers.get("has_next_data") or "__NEXT_DATA__" in html_snippet:
        next_evidence.append("__NEXT_DATA__ payload script present")
    if "/_next/" in scripts_joined or "/_next/" in styles_joined:
        next_evidence.append("/_next/ asset bundle paths observed")
    if next_evidence:
        indicators.append(
            FrameworkIndicator(
                name="Next.js",
                category="meta_framework",
                confidence="high" if len(next_evidence) >= 2 else "medium",
                score=min(1.0, 0.5 * len(next_evidence)),
                evidence=next_evidence,
            )
        )

    # Vue
    vue_evidence: list[str] = []
    if runtime_markers.get("has_vue_app"):
        vue_evidence.append("DOM element exposes __vue_app__ or __vue__ instance")
    if re.search(r"data-v-[0-9a-f]{6,}", html_snippet):
        vue_evidence.append("Scoped Vue style attribute data-v-* detected")
    if "vue" in scripts_joined:
        vue_evidence.append("Vue script reference observed")
    if vue_evidence:
        indicators.append(
            FrameworkIndicator(
                name="Vue",
                category="frontend_framework",
                confidence="high" if len(vue_evidence) >= 2 else "medium",
                score=min(1.0, 0.45 * len(vue_evidence) + 0.1),
                evidence=vue_evidence,
            )
        )

    # Angular
    ng_evidence: list[str] = []
    if runtime_markers.get("has_ng_version") or "ng-version=" in html_snippet:
        ng_evidence.append("Angular ng-version attribute observed")
    if re.search(r"_nghost-|_ngcontent-", html_snippet):
        ng_evidence.append("Angular style encapsulation attributes (_nghost/_ngcontent) observed")
    if ng_evidence:
        indicators.append(
            FrameworkIndicator(
                name="Angular",
                category="frontend_framework",
                confidence="high" if len(ng_evidence) >= 2 else "medium",
                score=min(1.0, 0.5 * len(ng_evidence)),
                evidence=ng_evidence,
            )
        )

    # Tailwind CSS
    tw_evidence: list[str] = []
    if "tailwind" in styles_joined or "tailwindcss" in scripts_joined:
        tw_evidence.append("Tailwind asset reference observed")
    if runtime_markers.get("tailwind_utility_hits", 0) >= 4:
        hits = runtime_markers["tailwind_utility_hits"]
        tw_evidence.append(f"Multiple Tailwind utility class patterns ({hits} matches)")
    if tw_evidence:
        indicators.append(
            FrameworkIndicator(
                name="Tailwind CSS",
                category="styling",
                confidence="high" if len(tw_evidence) >= 2 else "medium",
                score=min(1.0, 0.45 * len(tw_evidence) + 0.1),
                evidence=tw_evidence,
            )
        )

    # Vanilla / Server-Rendered fallback evidence
    if not any(i.category == "frontend_framework" for i in indicators):
        indicators.append(
            FrameworkIndicator(
                name="Vanilla HTML/JS",
                category="frontend_framework",
                confidence="medium",
                score=0.65,
                evidence=["No React, Vue, or Angular runtime markers detected in DOM or scripts"],
            )
        )

    return indicators
