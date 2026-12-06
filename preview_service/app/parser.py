from urllib.parse import urljoin

from bs4 import BeautifulSoup


def parse_metadata(html: str, page_url: str) -> dict[str, str | None]:
    soup = BeautifulSoup(html, "html.parser")

    title = soup.title.string.strip() if soup.title and soup.title.string else None

    description = soup.find("meta", attrs={"name": "description"})
    if description is None:
        description = soup.find("meta", attrs={"property": "og:description"})

    icon_tag = soup.find("link", attrs={"rel": "icon"})
    if icon_tag is not None and icon_tag.get("href"):
        favicon = urljoin(page_url, icon_tag.get("href"))
    else:
        favicon = urljoin(page_url, "/favicon.ico")

    return {
        "title": title,
        "description": description.get("content") if description else None,
        "favicon": favicon,
    }
