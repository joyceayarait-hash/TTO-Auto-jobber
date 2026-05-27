from __future__ import annotations

_LABEL_REQUIRED = ("text-gray-11", "font-semibold")
_VALUE_REQUIRED = ("text-gray-9", "mt-4")


def _classes(tag) -> list[str]:
    cls = tag.get("class")
    if cls is None:
        return []
    if isinstance(cls, str):
        return cls.split()
    return list(cls)


def _has_all(classes: list[str], required: tuple[str, ...]) -> bool:
    return all(r in classes for r in required)


def extract_from_html(html: str) -> dict[str, str]:
    """
    Generic label-value extractor for TikTok One's project detail panel.

    Pattern observed across pending/cooperation detail panels:
        <div class="text-gray-11 ... font-semibold">字段标签</div>
        <div class="text-gray-9 ... mt-4">字段值</div>

    Returns {label_text: value_text}. Duplicate labels: first occurrence wins.
    """
    if not html or not html.strip():
        return {}
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    out: dict[str, str] = {}
    for label_div in soup.find_all("div"):
        if not _has_all(_classes(label_div), _LABEL_REQUIRED):
            continue
        sibling = label_div.find_next_sibling("div")
        if sibling is None or not _has_all(_classes(sibling), _VALUE_REQUIRED):
            continue
        label = label_div.get_text(strip=True)
        value = sibling.get_text(separator="\n", strip=True)
        if label and label not in out:
            out[label] = value
    return out
