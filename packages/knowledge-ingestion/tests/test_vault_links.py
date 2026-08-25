from onenote_exporter.vault_links import iter_local_links


def test_iter_local_links_handles_parentheses_and_ignores_external_schemes() -> None:
    markdown = """
[Local](<Assets/report (final).pdf>)
[Balanced](Assets/a_(b).png)
[Web](https://example.com/file.pdf)
[Phone](tel:+441234)
[Legacy](onenote:#Page&section-id=1)
[Web root](/docs/api-reference)
```md
[Example only](missing.md)
```
[[Folder/Note|Alias]]
"""

    links = iter_local_links(markdown)

    assert [(link.path, link.is_wikilink) for link in links] == [
        ("Assets/report (final).pdf", False),
        ("Assets/a_(b).png", False),
        ("Folder/Note", True),
    ]
