from bs4 import BeautifulSoup

from app.ingest.onenote.html_parser import OneNoteHtmlParser


def test_find_asset_references_discovers_images_and_attachments() -> None:
    html = """
    <html>
      <body>
        <img src="https://graph.microsoft.com/v1.0/me/onenote/resources/image-1/content" />
        <img data-fullres-src="https://graph.microsoft.com/v1.0/me/onenote/resources/image-2/content" />
        <object
          data="https://graph.microsoft.com/v1.0/me/onenote/resources/file-1/content"
          data-attachment="specification.pdf">
        </object>
      </body>
    </html>
    """
    parser = OneNoteHtmlParser()

    soup = parser.parse(html)
    assets = parser.find_asset_references(soup)

    assert len(assets) == 3
    assert assets[0].kind == "image"
    assert assets[1].url.endswith("image-2/content")
    assert assets[2].kind == "attachment"
    assert assets[2].filename_hint == "specification.pdf"


def test_parse_returns_beautifulsoup_instance() -> None:
    parser = OneNoteHtmlParser()

    soup = parser.parse("<html><body><p>Hello</p></body></html>")

    assert isinstance(soup, BeautifulSoup)
