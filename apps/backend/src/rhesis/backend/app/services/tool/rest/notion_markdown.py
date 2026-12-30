"""Turn the text of Notion's MCP server into plain Markdown.

It answers in Markdown mixed with tags of its own, such as ``<toggle>``, ``<li>`` and
``<mention>``. Tags it does not document are left alone: they are what someone wrote.
"""

import html
import re
from typing import Callable, List

_ATTRIBUTES = r'(?:\s+[\w-]+="[^"]*")*'
_LITERAL = re.compile(
    r"^(?P<indent>[ \t]*)(?P<fence>`{3,})[^\n]*\n.*?^[ \t]*(?P=fence)[ \t]*$"
    r"|<code>(?P<code>.*?)</code>|\\(?P<bracket>[<>])",
    re.S | re.M,
)
_STASHED = re.compile("(?P<indent>^[ \t]*)?\x00(?P<number>\\d+)\x00", re.M)
_EMPHASIS = {"b": "**", "i": "*", "s": "~~"}
_LINK_TAGS = ("page", "database", "bookmark", "embed", "external_object_instance")
_FILE_TAGS = ("image", "file", "pdf", "video", "audio")
#: Tags that only group or style what is in them.
_WRAPPERS = (
    "p|u|span|toggle|callout|columns|column|tabs|tab|synced-block|synced-block-reference|mail"
    "|meeting-notes|meeting-notes-section-notes|meeting-notes-section-summary"
    "|meeting-notes-section-transcript|equation|table-of-contents|custom-block|folder"
)
_WRAPPER = re.compile(rf"</?(?:{_WRAPPERS}){_ATTRIBUTES}\s*/?>")


def _attribute(attributes: str, name: str) -> str:
    match = re.search(rf'(?:^|\s){name}="([^"]*)"', attributes)
    return match[1] if match else ""


def _replace(text: str, tag: str, render: Callable[[str, str], str]) -> str:
    """Replace each *tag*, inner ones first, with ``render(attributes, body)``.

    A tag that starts its line can be indented with everything in it, because it is
    in a list. The body comes without that indent, and the result gets it back.
    """
    pattern = re.compile(
        rf"(?P<indent>^[ \t]*)?<{tag}(?P<attributes>{_ATTRIBUTES})\s*"
        rf"(?:/>|(?<!/)>(?P<body>(?:(?!<{tag}[\s>]).)*?)</{tag}>)",
        re.S | re.M,
    )

    def substitute(match: re.Match) -> str:
        indent = match["indent"] or ""
        body = re.sub(rf"^{indent}", "", match["body"] or "", flags=re.M).strip("\n")
        return _indent(render(match["attributes"], body), indent, first=indent)

    count = 1
    while count:
        text, count = pattern.subn(substitute, text)
    return text


def _indent(text: str, indent: str, *, first: str) -> str:
    lines = text.split("\n")
    return "\n".join(
        [first + lines[0], *(indent + line if line.strip() else line for line in lines[1:])]
    )


def _emphasis(marker: str) -> Callable[[str, str], str]:
    def render(_: str, body: str) -> str:
        text = body.strip()
        # Markdown wants the spaces outside.
        return body.replace(text, f"{marker}{text}{marker}", 1) if text else body

    return render


def _link(attributes: str, body: str) -> str:
    label = " ".join(body.split())
    # People, uploaded files and databases have addresses only Notion understands, and a
    # person's contains their email address.
    url = _attribute(attributes, "url") or _attribute(attributes, "source")
    if not url.startswith(("http://", "https://")):
        return label
    return f"[{label}]({url})" if label else url


def _preview(attributes: str, _: str) -> str:
    return _attribute(attributes, "source")


def _date(attributes: str, _: str) -> str:
    moments = (
        f"{_attribute(attributes, side)} {_attribute(attributes, f'{side}-time')}".strip()
        for side in ("start", "end")
    )
    return " to ".join(moment for moment in moments if moment)


def _heading(level: str) -> Callable[[str, str], str]:
    return lambda _, body: f"{'#' * int(level)} {body.strip()}" if body.strip() else ""


def _toggle(attributes: str, body: str) -> str:
    heading = _attribute(attributes, "heading")
    return _heading(heading[1])(attributes, body) if heading else body


def _item(marker: str) -> Callable[[str, str], str]:
    return lambda _, body: _indent(body.strip(), " " * len(marker), first=marker)


def _list(attributes: str, body: str) -> str:
    marker = "1. " if _attribute(attributes, "numbered") else "- "
    return re.sub(r"\n{2,}", "\n", _replace(body, "li", _item(marker)))


def _todo(attributes: str, body: str) -> str:
    done = _attribute(attributes, "checked") == "true"
    return _item("- [x] " if done else "- [ ] ")(attributes, body)


def _quote(_: str, body: str) -> str:
    return "\n".join(f"> {line}".rstrip() for line in body.strip().split("\n"))


def _table(attributes: str, body: str) -> str:
    rows = [
        [
            re.sub(r"(?<!\\)\|", r"\\|", re.sub(r"\n+", "<br>", cell.strip()))
            for cell in re.findall(rf"<t[hd]{_ATTRIBUTES}\s*>(.*?)</t[hd]>", row, re.S)
        ]
        for row in re.findall(rf"<tr{_ATTRIBUTES}\s*>(.*?)</tr>", body, re.S)
    ]
    if not rows:
        return ""
    if _attribute(attributes, "header-row") != "true":
        rows.insert(0, [""] * len(rows[0]))  # a Markdown table can't do without a header
    rows.insert(1, ["---"] * len(rows[0]))
    return "\n".join(f"| {' | '.join(row)} |" for row in rows)


def to_markdown(text: str) -> str:
    """Plain Markdown for the ``<content>`` of a page."""
    literals: List[str] = []

    def stash(match: re.Match) -> str:
        """Put aside what must stay as it is: code, and brackets that are no tag."""
        indent = match["indent"] or ""
        if match["fence"]:
            literals.append(re.sub(rf"^{indent}", "", match[0], flags=re.M))
        elif match["bracket"]:
            literals.append(match["bracket"])
        else:
            quotes = "``" if "`" in match["code"] else "`"
            literals.append(f"{quotes}{match['code']}{quotes}")
        return f"{indent}\x00{len(literals) - 1}\x00"

    def restore(match: re.Match) -> str:
        indent = match["indent"] or ""
        return _indent(literals[int(match["number"])], indent, first=indent)

    text = _LITERAL.sub(stash, text.replace("\x00", ""))
    for tag, marker in _EMPHASIS.items():
        text = _replace(text, tag, _emphasis(marker))
    for tag in (*_LINK_TAGS, *_FILE_TAGS, "mention"):
        text = _replace(text, tag, _link)
    text = _replace(text, "link-preview", _preview)
    # What the server cannot return, such as the content of an embed.
    text = _replace(text, "unknown", lambda attributes, _: _link(attributes, "Embedded item"))
    text = _replace(text, "date", _date)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = _replace(text, "table", _table)
    # One tag for both kinds of list, because they can be in each other.
    text = re.sub(rf"<ol{_ATTRIBUTES}\s*>", '<ul numbered="true">', text).replace("</ol>", "</ul>")
    for tag, render in (("ul", _list), ("todo", _todo), ("toggle", _toggle), ("quote", _quote)):
        text = _replace(text, tag, render)
    for level in "1234":
        text = _replace(text, f"h{level}", _heading(level))
    text = _WRAPPER.sub("", text)
    text = html.unescape(re.sub(r"\\([^A-Za-z0-9\s|])", r"\1", text))
    text = re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", text).strip()
    return _STASHED.sub(restore, text)
