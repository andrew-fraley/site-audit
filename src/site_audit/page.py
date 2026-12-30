"""One fetched HTML page plus small read-only helpers that checks use (SPEC 8).

The HTML is parsed once, on first use. Helpers return None or empty values
when something is absent; deciding what absence means is the check's job.
"""

from dataclasses import dataclass, field
from functools import cached_property
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

# Elements whose text a visitor never sees on the page.
_INVISIBLE_TAGS = ["script", "style", "noscript", "template", "head", "svg"]
_HIDDEN_STYLE = ("display:none", "visibility:hidden")


@dataclass
class Page:
    url: str
    status: int
    html: str
    headers: dict[str, str] = field(default_factory=dict)  # keys lowercased by the fetch layer
    is_unrendered_shell: bool = False  # JS shell; we never render pages (SPEC 6.6, G5)

    @cached_property
    def soup(self) -> BeautifulSoup:
        return BeautifulSoup(self.html, "lxml")

    def title(self) -> str | None:
        """Text of the first <title>, whitespace collapsed; None if there is no tag."""
        tag = self.soup.find("title")
        if tag is None:
            return None
        return " ".join(tag.get_text().split())

    def meta(self, key: str) -> str | None:
        """Content of the first <meta name=key> or <meta property=key> (case-insensitive)."""
        key = key.lower()
        for tag in self.soup.find_all("meta"):
            name = str(tag.get("name") or tag.get("property") or "").strip().lower()
            if name == key:
                return str(tag.get("content") or "").strip()
        return None

    def images(self) -> list[Tag]:
        """Every <img> tag, in page order."""
        return self.soup.find_all("img")

    def links(self) -> list[tuple[str, str]]:
        """(absolute URL, link text) for every <a href>, fragments dropped, in page order."""
        found = []
        for tag in self.soup.find_all("a", href=True):
            href = str(tag["href"]).strip()
            if not href or href.startswith("#"):
                continue
            absolute = urljoin(self.url, href).split("#", 1)[0]
            found.append((absolute, " ".join(tag.get_text(" ").split())))
        return found

    def link_rel(self, rel: str) -> str | None:
        """href of the first <link rel=...> with this rel value, made absolute."""
        for tag in self.soup.find_all("link", href=True):
            if rel in [value.lower() for value in (tag.get("rel") or [])]:
                return urljoin(self.url, str(tag["href"]).strip())
        return None

    @cached_property
    def visible_text(self) -> str:
        """Text a visitor would see: no scripts, styles, or hidden elements; spaces collapsed."""
        # A fresh parse, because removing elements would otherwise damage self.soup.
        soup = BeautifulSoup(self.html, "lxml")
        for tag in soup.find_all(_INVISIBLE_TAGS):
            tag.decompose()
        for tag in soup.find_all(_is_hidden):
            tag.decompose()
        return " ".join(soup.get_text(" ").split())


def _is_hidden(tag: Tag) -> bool:
    if tag.has_attr("hidden"):
        return True
    style = str(tag.get("style") or "").replace(" ", "").lower()
    return any(rule in style for rule in _HIDDEN_STYLE)
