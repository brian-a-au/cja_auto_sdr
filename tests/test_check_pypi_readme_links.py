from __future__ import annotations

import io
import tarfile
import zipfile
from pathlib import Path

import pytest
from scripts import check_pypi_readme_links

ROOT = Path(__file__).resolve().parents[1]


def _metadata(description: str) -> bytes:
    return (
        "Metadata-Version: 2.4\n"
        "Name: example\n"
        "Version: 1.0.0\n"
        "Description-Content-Type: text/markdown\n"
        "\n"
        f"{description}"
    ).encode()


def test_readme_has_no_pypi_unsafe_relative_links() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    issues = check_pypi_readme_links.find_unsupported_relative_links(readme)

    assert issues == []


def test_find_unsupported_relative_links_allows_urls_and_fragments() -> None:
    markdown = "[Docs](https://example.com/docs) [Email](mailto:help@example.com) [Local](#install)"

    issues = check_pypi_readme_links.find_unsupported_relative_links(markdown)

    assert issues == []


def test_find_unsupported_relative_links_reports_nested_image_and_outer_targets() -> None:
    markdown = "[![Build](https://img.example/badge.svg)](tests/)\n\n[Guide](docs/GUIDE.md)"

    issues = check_pypi_readme_links.find_unsupported_relative_links(markdown)

    assert issues == [
        check_pypi_readme_links.LinkIssue(line=1, target="tests/"),
        check_pypi_readme_links.LinkIssue(line=3, target="docs/GUIDE.md"),
    ]


def test_find_unsupported_relative_links_reports_reference_and_html_targets() -> None:
    markdown = (
        "[Guide][guide]\n"
        "\n"
        "[guide]: <docs/GUIDE WITH SPACES.md>\n"
        '<a href="docs/API.md">API</a>\n'
        '<img src="images/example.png" />\n'
    )

    issues = check_pypi_readme_links.find_unsupported_relative_links(markdown)

    assert issues == [
        check_pypi_readme_links.LinkIssue(line=3, target="docs/GUIDE WITH SPACES.md"),
        check_pypi_readme_links.LinkIssue(line=4, target="docs/API.md"),
        check_pypi_readme_links.LinkIssue(line=4, target="images/example.png"),
    ]


def test_find_unsupported_relative_links_ignores_code_contexts() -> None:
    markdown = "`[Inline](docs/INLINE.md)`\n```markdown\n[Block](docs/BLOCK.md)\n```\n"

    issues = check_pypi_readme_links.find_unsupported_relative_links(markdown)

    assert issues == []


def test_read_long_description_reads_wheel_metadata(tmp_path: Path) -> None:
    wheel = tmp_path / "example-1.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, mode="w") as archive:
        archive.writestr("example-1.0.0.dist-info/METADATA", _metadata("[Docs](https://example.com)\n"))

    description = check_pypi_readme_links.read_long_description(wheel)

    assert description == "[Docs](https://example.com)\n"


def test_read_long_description_reads_sdist_metadata(tmp_path: Path) -> None:
    sdist = tmp_path / "example-1.0.0.tar.gz"
    metadata = _metadata("[Docs](https://example.com)\n")
    info = tarfile.TarInfo("example-1.0.0/PKG-INFO")
    info.size = len(metadata)
    with tarfile.open(sdist, mode="w:gz") as archive:
        archive.addfile(info, io.BytesIO(metadata))

    description = check_pypi_readme_links.read_long_description(sdist)

    assert description == "[Docs](https://example.com)\n"


def test_check_paths_reports_artifact_and_line(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text("# Example\n\n[Guide](docs/GUIDE.md)\n", encoding="utf-8")

    errors = check_pypi_readme_links.check_paths([readme])

    assert errors == [f"{readme}:3: unsupported relative PyPI README link: docs/GUIDE.md"]


def test_check_paths_rejects_non_inline_links_in_built_metadata(tmp_path: Path) -> None:
    wheel = tmp_path / "example-1.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, mode="w") as archive:
        archive.writestr(
            "example-1.0.0.dist-info/METADATA",
            _metadata("[Guide][guide]\n\n[guide]: docs/GUIDE.md\n"),
        )

    sdist = tmp_path / "example-1.0.0.tar.gz"
    metadata = _metadata('<a href="docs/API.md">API</a>\n')
    info = tarfile.TarInfo("example-1.0.0/PKG-INFO")
    info.size = len(metadata)
    with tarfile.open(sdist, mode="w:gz") as archive:
        archive.addfile(info, io.BytesIO(metadata))

    errors = check_pypi_readme_links.check_paths([wheel, sdist])

    assert errors == [
        f"{wheel}:3: unsupported relative PyPI README link: docs/GUIDE.md",
        f"{sdist}:1: unsupported relative PyPI README link: docs/API.md",
    ]


def test_main_exits_nonzero_for_unsupported_link(tmp_path: Path, monkeypatch, capsys) -> None:
    readme = tmp_path / "README.md"
    readme.write_text("[Guide](docs/GUIDE.md)\n", encoding="utf-8")
    monkeypatch.setattr(check_pypi_readme_links.sys, "argv", ["check_pypi_readme_links.py", str(readme)])

    with pytest.raises(SystemExit) as excinfo:
        check_pypi_readme_links.main()

    assert excinfo.value.code == 1
    assert "PyPI README link check FAILED" in capsys.readouterr().out


# Each case below is valid CommonMark that a line by line reading gets wrong.
@pytest.mark.parametrize(
    ("markdown", "expected"),
    [
        pytest.param("Text\n\n    [Code](docs/CODE.md)\n", [], id="indented-code-block"),
        pytest.param("```\n``` text after the fence\n[Code](docs/CODE.md)\n```\n", [], id="closing-fence-with-text"),
        pytest.param(
            "```a`b\n[Guide](docs/GUIDE.md)\n",
            [check_pypi_readme_links.LinkIssue(line=1, target="docs/GUIDE.md")],
            id="backtick-in-info-string-is-no-fence",
        ),
        pytest.param("`code [Code](docs/CODE.md)\nmore code`\n", [], id="code-span-over-two-lines"),
        pytest.param("[a]`x`(docs/CODE.md)\n", [], id="removed-span-joins-no-link"),
        pytest.param("\\[Text](docs/TEXT.md)\n", [], id="escaped-bracket"),
        pytest.param(
            "[Guide]\n\n[guide]:\n  docs/GUIDE.md\n",
            [check_pypi_readme_links.LinkIssue(line=3, target="docs/GUIDE.md")],
            id="reference-target-on-next-line",
        ),
        pytest.param("Text\n[guide]: docs/GUIDE.md\n", [], id="reference-definition-cannot-interrupt-a-paragraph"),
    ],
)
def test_find_unsupported_relative_links_reads_markdown_as_commonmark(markdown, expected) -> None:
    assert check_pypi_readme_links.find_unsupported_relative_links(markdown) == expected


def test_find_unsupported_relative_links_strips_ascii_whitespace_from_html_attributes() -> None:
    markdown = '<a href=" //cdn.example.com/x ">CDN</a>\n\n<img src="\n https://img.example/a.png\t" />\n'

    assert check_pypi_readme_links.find_unsupported_relative_links(markdown) == []


def test_find_unsupported_relative_links_reports_a_stripped_html_target() -> None:
    markdown = '<a href=" docs/API.md ">API</a>\n'

    issues = check_pypi_readme_links.find_unsupported_relative_links(markdown)

    assert issues == [check_pypi_readme_links.LinkIssue(line=1, target="docs/API.md")]


def test_find_unsupported_relative_links_keeps_the_allowed_targets() -> None:
    markdown = (
        "[a](//cdn.example.com/x) [b](ftp://example.com/x) [c](data:text/plain,x) [d]()\n\n"
        '<a href="">empty</a> <a href="#top">top</a>\n\n'
        "[e](./docs/E.md) [f](/docs/F.md) ![g](images/G.png)\n"
    )

    issues = check_pypi_readme_links.find_unsupported_relative_links(markdown)

    assert issues == [
        check_pypi_readme_links.LinkIssue(line=5, target="./docs/E.md"),
        check_pypi_readme_links.LinkIssue(line=5, target="/docs/F.md"),
        check_pypi_readme_links.LinkIssue(line=5, target="images/G.png"),
    ]


def test_find_unsupported_relative_links_reports_an_unused_reference_definition() -> None:
    issues = check_pypi_readme_links.find_unsupported_relative_links("Text\n\n[unused]: docs/UNUSED.md\n")

    assert issues == [check_pypi_readme_links.LinkIssue(line=3, target="docs/UNUSED.md")]


def test_find_unsupported_relative_links_reports_the_line_of_an_html_block_tag() -> None:
    markdown = "# Title\n\n<p>\n  <a href='docs/A.md'>A</a>\n</p>\n"

    issues = check_pypi_readme_links.find_unsupported_relative_links(markdown)

    assert issues == [check_pypi_readme_links.LinkIssue(line=4, target="docs/A.md")]


def test_read_long_description_decodes_metadata_as_utf8(tmp_path: Path) -> None:
    wheel = tmp_path / "example-1.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, mode="w") as archive:
        archive.writestr("example-1.0.0.dist-info/METADATA", _metadata("Grüße [Docs](docs/Ü.md)\n"))

    assert check_pypi_readme_links.read_long_description(wheel) == "Grüße [Docs](docs/Ü.md)\n"
    assert check_pypi_readme_links.check_paths([wheel]) == [
        f"{wheel}:1: unsupported relative PyPI README link: docs/Ü.md"
    ]


def test_check_paths_reports_metadata_that_is_not_utf8(tmp_path: Path) -> None:
    wheel = tmp_path / "example-1.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, mode="w") as archive:
        archive.writestr("example-1.0.0.dist-info/METADATA", _metadata("Text\n") + b"\xff\n")

    errors = check_pypi_readme_links.check_paths([wheel])

    assert len(errors) == 1
    assert errors[0].startswith(f"{wheel}: metadata is not UTF-8")


def test_main_exits_zero_when_every_link_is_allowed(tmp_path: Path, monkeypatch, capsys) -> None:
    readme = tmp_path / "README.md"
    readme.write_text("[Docs](https://example.com)\n", encoding="utf-8")
    monkeypatch.setattr(check_pypi_readme_links.sys, "argv", ["check_pypi_readme_links.py", str(readme)])

    check_pypi_readme_links.main()

    assert "PyPI README link check OK: 1 artifact(s) validated" in capsys.readouterr().out


def test_an_inline_link_is_reported_on_its_own_line_when_a_definition_has_its_target() -> None:
    markdown = "[Inline](docs/GUIDE.md) ![Picture](docs/GUIDE.md)\n\n[Used][ref] ![Used][ref]\n\n[ref]: docs/GUIDE.md\n"

    issues = check_pypi_readme_links.find_unsupported_relative_links(markdown)

    assert issues == [
        check_pypi_readme_links.LinkIssue(line=1, target="docs/GUIDE.md"),
        check_pypi_readme_links.LinkIssue(line=1, target="docs/GUIDE.md"),
        check_pypi_readme_links.LinkIssue(line=5, target="docs/GUIDE.md"),
    ]


@pytest.mark.parametrize(
    "paragraph",
    [
        pytest.param("Text\nmore text [A](docs/A.md)\n", id="after-a-line-break"),
        pytest.param("`code over\ntwo lines` [A](docs/A.md)\n", id="after-a-code-span-over-two-lines"),
        pytest.param('[T](https://example.com "title over\ntwo lines") [A](docs/A.md)\n', id="after-a-title"),
        pytest.param("![alt over\ntwo lines](https://img.example/a.png) [A](docs/A.md)\n", id="after-alt-text"),
        pytest.param('<span\nclass="x"></span> <a href="docs/A.md">A</a>\n', id="after-inline-html"),
    ],
)
def test_a_target_in_a_paragraph_is_reported_at_the_first_line_of_the_paragraph(paragraph) -> None:
    issues = check_pypi_readme_links.find_unsupported_relative_links("# Title\n\n" + paragraph)

    assert issues == [check_pypi_readme_links.LinkIssue(line=3, target="docs/A.md")]


def test_main_says_how_lines_are_counted(tmp_path: Path, monkeypatch, capsys) -> None:
    readme = tmp_path / "README.md"
    readme.write_text("Text\n[Guide](docs/GUIDE.md)\n", encoding="utf-8")
    monkeypatch.setattr(check_pypi_readme_links.sys, "argv", ["check_pypi_readme_links.py", str(readme)])

    with pytest.raises(SystemExit):
        check_pypi_readme_links.main()

    out = capsys.readouterr().out
    assert f"{readme}:1: unsupported relative PyPI README link: docs/GUIDE.md" in out
    assert "reported at the first line of that block" in out
