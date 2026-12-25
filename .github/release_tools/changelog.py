"""
Changelog generation for the Rhesis release tool.
"""

import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from release_tools.config import (
    COMPONENTS,
    DOCS_CHANGELOG,
    PLATFORM_CHANGELOG,
    format_component_name,
)
from release_tools.entries import SECTIONS, UPGRADE_NOTES_HEADING
from release_tools.utils import call_gemini_api, info, success, warn

UNRELEASED_MARKER = "## [Unreleased]"
VERSION_HEADING = re.compile(r"^## \[([^\]]+)\]")
PLATFORM_RELEASE_HEADING = "### Platform Release"
SUMMARY_HEADING = "### Summary of Changes"
DERIVED_HEADINGS = (PLATFORM_RELEASE_HEADING, SUMMARY_HEADING)
NO_UPGRADE_NOTES = "None. No configuration or infrastructure changes are needed."
# A person deletes this from each generated section once they have checked it.
NO_CHANGES = "No changes in this release."
DRAFT_MARKER = "<!-- TODO: review and edit this draft -->"


def generate_component_summary_with_llm(
    api_key: str,
    component: str,
    version: str,
    notes: str,
) -> Optional[str]:
    """Generate a brief component summary for platform changelog using Gemini API"""
    if not api_key:
        warn(f"No Gemini API key available. Skipping LLM summary generation for {component}")
        return None

    prompt = f"""Generate a brief bullet point summary of changes for version {version} of the
{format_component_name(component)} component.

Use only what this changelog entry says:

{notes}

Focus on what matters most to users. Format as 2-4 bullet points using simple dashes (-). Keep each
point concise and informative, in plain words, without pull request numbers.

Return ONLY the bullet points without any additional text or explanations."""

    return call_gemini_api(api_key, prompt)


GENERATION_FAILED = "- TODO: changelog generation failed"


def placeholder_entry(component: str) -> str:
    """Unmissable stand-in for a changelog section the LLM failed to produce.

    Never fabricate the section from commit subjects -- it reads as real prose, and two releases
    shipped it before anyone noticed.
    """
    return f"{GENERATION_FAILED} for {component}; write this section by hand.\n"


def _unreleased_bounds(lines: List[str], changelog_path: Path) -> tuple[int, int]:
    """Line range of the [Unreleased] section: its heading, and the next version heading or EOF."""
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == UNRELEASED_MARKER)
    except StopIteration:
        raise ValueError(f"{changelog_path} has no '{UNRELEASED_MARKER}' heading")

    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")),
        len(lines),
    )
    return start, end


def unreleased_in(text: str) -> str:
    """What a changelog's text has under [Unreleased], or an empty string."""
    lines = text.split("\n")
    bounds = _entry_bounds(lines, "Unreleased")
    return "\n".join(lines[bounds[0] + 1 : bounds[1]]).strip() if bounds else ""


def read_unreleased(changelog_path: Path) -> str:
    """The hand-written entries under [Unreleased], or an empty string."""
    if not changelog_path.exists():
        return ""
    lines = changelog_path.read_text().split("\n")
    start, end = _unreleased_bounds(lines, changelog_path)
    return "\n".join(lines[start + 1 : end]).strip()


def take_unreleased(changelog_path: Path) -> str:
    """Cut the hand-written entries out of [Unreleased], leaving its heading, and return them."""
    entries = read_unreleased(changelog_path)
    if entries:
        lines = changelog_path.read_text().split("\n")
        start, end = _unreleased_bounds(lines, changelog_path)
        lines[start + 1 : end] = [""]
        changelog_path.write_text("\n".join(lines))
    return entries


def _sections(text: str) -> List[Tuple[Optional[str], List[str]]]:
    """Split changelog text into (### heading, lines) pairs; text before any heading gets None."""
    sections: List[Tuple[Optional[str], List[str]]] = [(None, [])]
    for line in text.split("\n"):
        if line.startswith("### "):
            sections.append((line.strip(), []))
        else:
            sections[-1][1].append(line)
    trimmed = [(heading, "\n".join(lines).strip().split("\n")) for heading, lines in sections]
    return [(heading, lines) for heading, lines in trimmed if heading or lines != [""]]


def merge_entries(handwritten: str, generated: str) -> str:
    """Put the hand-written entries under the matching ### headings of the generated ones.

    Hand-written entries go first under a shared heading. Sections follow the order of SECTIONS,
    after any text without a heading and before headings of their own.
    """
    handwritten_sections = _sections(handwritten)
    # The LLM is told to leave these out but still copies some back verbatim (0.23.0).
    handwritten_bullets = {
        line.strip() for _, lines in handwritten_sections for line in lines if line.startswith("- ")
    }
    remaining: Dict[str, Tuple[Optional[str], List[str]]] = {}
    for heading, lines in handwritten_sections:
        # A heading can appear twice, and both parts have to survive.
        remaining.setdefault((heading or "").lower(), (heading, []))[1].extend(lines)
    merged = []
    for heading, lines in _sections(generated):
        lines = [line for line in lines if line.strip() not in handwritten_bullets]
        _, own = remaining.pop((heading or "").lower(), (heading, []))
        if not own and not any(line.strip() for line in lines):
            continue
        merged.append((heading, own + lines))
    merged.extend(remaining.values())

    order = {f"### {name}".lower(): n for n, name in enumerate(SECTIONS)}
    merged.sort(key=lambda s: order.get(s[0].lower(), len(SECTIONS)) if s[0] else -1)

    return "\n\n".join(
        f"{heading}\n\n" + "\n".join(lines) if heading else "\n".join(lines)
        for heading, lines in merged
    )


def take_upgrade_notes(changelog_path: Path) -> str:
    """Cut the hand-written upgrade notes out of [Unreleased] and return them.

    Returns an empty string when there are none.
    """
    lines = changelog_path.read_text().split("\n")
    start, end = _unreleased_bounds(lines, changelog_path)

    heading = next(
        (i for i in range(start + 1, end) if lines[i].strip() == UPGRADE_NOTES_HEADING), None
    )
    if heading is None:
        return ""

    stop = next((i for i in range(heading + 1, end) if lines[i].startswith("### ")), end)
    notes = "\n".join(lines[heading + 1 : stop]).strip()

    del lines[heading:stop]
    changelog_path.write_text("\n".join(lines))
    return notes


def _insert_under_unreleased(changelog_path: Path, entry: str) -> None:
    """Insert an entry below the [Unreleased] section, above the newest released version."""
    lines = changelog_path.read_text().split("\n")
    _, insert_at = _unreleased_bounds(lines, changelog_path)

    lines[insert_at:insert_at] = entry.split("\n") + [""]
    changelog_path.write_text("\n".join(lines))


def _entry_bounds(lines: List[str], version: str) -> Optional[Tuple[int, int]]:
    """Line range of a version's entry: its heading, and the next version heading or EOF."""
    names = [
        (i, m.group(1).lstrip("v"))
        for i, line in enumerate(lines)
        if (m := VERSION_HEADING.match(line))
    ]
    start = next((i for i, name in names if name == version.strip().lstrip("v")), None)
    if start is None:
        return None
    return start, next((i for i, _ in names if i > start), len(lines))


def reopen_entry(changelog_path: Path, version: str) -> Optional[bool]:
    """Move a version's entry back under [Unreleased], to write it again with later changes.

    What the tool derives from other text is dropped. Returns whether the entry was still an
    unreviewed draft, or None when the version has no entry.
    """
    lines = changelog_path.read_text().split("\n")
    bounds = _entry_bounds(lines, version)
    if bounds is None:
        return None
    start, end = bounds
    body = "\n".join(lines[start + 1 : end])
    del lines[start:end]

    kept = []
    for heading, section in _sections(body.replace(DRAFT_MARKER, "")):
        text = "\n".join(section).strip()
        if heading in DERIVED_HEADINGS or text in ("", NO_CHANGES, NO_UPGRADE_NOTES):
            continue
        kept.append(f"{heading}\n\n{text}" if heading else text)

    _, insert_at = _unreleased_bounds(lines, changelog_path)
    if kept:
        lines[insert_at:insert_at] = "\n\n".join(kept).split("\n") + [""]
    changelog_path.write_text("\n".join(lines))
    return DRAFT_MARKER in body


def update_component_changelog(
    component: str,
    new_version: str,
    body: str,
    repo_root: Path,
    dry_run: bool = False,
    draft: bool = True,
) -> bool:
    """Write the new version's entry: the [Unreleased] entries plus `body`."""
    if component not in COMPONENTS:
        warn(f"No changelog path defined for component: {component}")
        return False

    changelog_path = repo_root / COMPONENTS[component].changelog_path

    if dry_run:
        info(f"Would update changelog: {COMPONENTS[component].changelog_path}")
        info("New content:")
        print("\n".join(merge_entries(read_unreleased(changelog_path), body).split("\n")[:10]))
        return True

    # Create changelog if it doesn't exist
    if not changelog_path.exists():
        changelog_path.parent.mkdir(parents=True, exist_ok=True)

        header = f"""# {format_component_name(component)} Changelog

All notable changes to the {component} component will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

{UNRELEASED_MARKER}

"""
        changelog_path.write_text(header)

    date = datetime.now().strftime("%Y-%m-%d")
    entries = merge_entries(take_unreleased(changelog_path), body) or NO_CHANGES
    _insert_under_unreleased(
        changelog_path,
        f"## [{new_version}] - {date}\n\n{f'{DRAFT_MARKER}\n\n' if draft else ''}{entries}\n",
    )
    success(f"Updated changelog: {COMPONENTS[component].changelog_path}")
    return True


def update_platform_changelog(
    component_versions: Dict[str, str],
    new_version: str,
    api_key: str,
    repo_root: Path,
    dry_run: bool = False,
    upgrade_notes: str = "",
) -> bool:
    """Write the platform entry as a draft, from the component entries already written.

    `upgrade_notes` replaces the hand-written upgrade steps, which it already includes.
    """
    if dry_run:
        info(f"Would update platform changelog: {PLATFORM_CHANGELOG}")
        info("Platform changelog would include LLM-generated summaries for each component")
        return True

    changelog_path = repo_root / PLATFORM_CHANGELOG
    date = datetime.now().strftime("%Y-%m-%d")

    # Generate platform changelog entry
    platform_entry = f"""## [{new_version}] - {date}

{DRAFT_MARKER}

{PLATFORM_RELEASE_HEADING}

This release includes the following component versions:
"""

    # Add component versions
    for component, version in component_versions.items():
        if component != "platform":
            platform_entry += f"- **{format_component_name(component)} {version}**\n"

    summary = f"\n{SUMMARY_HEADING}\n\n"

    # Generate summaries for each component
    for component, version in component_versions.items():
        if component != "platform":
            path = repo_root / COMPONENTS[component].changelog_path
            notes = extract_release_notes(path.read_text(), version) if path.exists() else ""
            generated = [line for line in notes.splitlines() if line.startswith("- ")]
            failed = [line for line in generated if line.startswith(GENERATION_FAILED)]

            component_name = format_component_name(component)
            summary += f"**{component_name} v{version}:**\n"

            component_summary = None
            if len(generated) > len(failed):
                component_summary = generate_component_summary_with_llm(
                    api_key, component, version, notes
                )

            if component_summary:
                summary += f"{component_summary}\n\n"
            elif generated:
                summary += f"{placeholder_entry(component)}\n"
            else:
                summary += "Initial release or no significant changes.\n\n"

    summary += "See individual component changelogs for detailed changes:\n"

    for component in component_versions:
        if component != "platform" and component in COMPONENTS:
            changelog_path_rel = COMPONENTS[component].changelog_path
            summary += f"- [{format_component_name(component)} Changelog]({changelog_path_rel})\n"

    summary += "\n"

    # Cut [Unreleased] only now, after the calls above, so a failure leaves it intact.
    # Every release says whether self-hosters must act, so "None" is a statement, not a gap.
    handwritten_steps = take_upgrade_notes(changelog_path)
    upgrade_notes = upgrade_notes or handwritten_steps or NO_UPGRADE_NOTES
    platform_entry += f"\n{UPGRADE_NOTES_HEADING}\n\n{upgrade_notes}\n"
    handwritten = take_unreleased(changelog_path)
    if handwritten:
        platform_entry += f"\n{handwritten}\n"
    platform_entry += summary

    _insert_under_unreleased(changelog_path, platform_entry)
    success(f"Updated platform changelog: {PLATFORM_CHANGELOG}")
    return True


DOCS_DRAFT_MARKER = "{/* TODO: review and edit this draft */}"
DOCS_COMPONENT_ORDER = ("backend", "frontend", "sdk", "polyphemus")
DOCS_SELF_HOSTING_HEADING = "### Self-Hosting"
DOCS_UPGRADE_LINK = (
    "Read the upgrade steps in the [{version} release notes]"
    "(https://github.com/rhesis-ai/rhesis/blob/main/CHANGELOG.md) before upgrading. "
    "See [Upgrading](/self-hosting/upgrading)."
)


def upgrade_notes_for(text: str, version: str) -> str:
    """The self-host upgrade steps a platform changelog entry records, or "" when it says none."""
    lines = text.splitlines()
    bounds = _entry_bounds(lines, version)
    if bounds is None:
        return ""
    start, end = bounds
    heading = next(
        (i for i in range(start, end) if lines[i].strip() == UPGRADE_NOTES_HEADING), None
    )
    if heading is None:
        return ""
    stop = next((i for i in range(heading + 1, end) if lines[i].startswith("### ")), end)
    notes = "\n".join(lines[heading + 1 : stop]).strip()
    return "" if notes == NO_UPGRADE_NOTES else notes


def _mdx_safe(text: str) -> str:
    """Escape `{`, `}` and `<` outside code, which MDX would read as JSX and fail to render."""
    out = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        if in_fence or line.lstrip().startswith("```"):
            out.append(line)
            continue
        # Odd-numbered parts of a split on backticks are inline code, already literal in MDX.
        parts = line.split("`")
        for i in range(0, len(parts), 2):
            parts[i] = re.sub(r"(?<!\\)([{}<])", r"\\\1", parts[i])
        out.append("`".join(parts))
    return "\n".join(out)


def _with_self_hosting(body: str, version: str) -> str:
    """Put the link to the full upgrade steps at the end of the Self-Hosting section.

    The section is added at the end when the model left it out; when it wrote one, the link goes
    there, wherever the section is.
    """
    link = DOCS_UPGRADE_LINK.format(version=version)
    lines = body.rstrip().splitlines()
    start = next(
        (i for i, line in enumerate(lines) if line.strip() == DOCS_SELF_HOSTING_HEADING), None
    )
    if start is None:
        return f"{body.rstrip()}\n\n{DOCS_SELF_HOSTING_HEADING}\n\n{link}"
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("### ")), len(lines))
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    lines[end:end] = ["", link]
    return "\n".join(lines)


def extract_release_notes(text: str, version: str) -> str:
    """Return the Unreleased notes and the entry for `version`, without older releases.

    The component changelogs put the new version directly below a long hand-written Unreleased
    section. A character cap therefore cuts off the entry the release just generated; selecting by
    heading keeps both parts and leaves every older release out.
    """
    sections: List[Tuple[str, List[str]]] = []
    current_version: Optional[str] = None
    current_lines: List[str] = []

    for line in text.splitlines():
        match = VERSION_HEADING.match(line)
        if match:
            if current_version is not None:
                sections.append((current_version, current_lines))
            current_version = match.group(1).strip()
            current_lines = [line]
        elif current_version is not None:
            current_lines.append(line)

    if current_version is not None:
        sections.append((current_version, current_lines))

    wanted = version.strip().lstrip("v").lower()
    selected = []
    for section_version, lines in sections:
        name = section_version.lstrip("v").lower()
        if name != "unreleased" and name != wanted:
            continue
        body = "\n".join(lines).replace(f"{DRAFT_MARKER}\n\n", "").strip()
        # A bare heading has no release notes for the model to read.
        if body and body != lines[0].strip():
            selected.append(body)
    return "\n\n".join(selected)


def _docs_style_reference(repo_root: Path) -> str:
    """Intro plus the newest reviewed entry from the docs changelog.

    Cutting at the second `## [` heading shows the model a whole entry, including its Highlights
    sections, instead of stopping partway through one.
    """
    path = repo_root / DOCS_CHANGELOG
    if not path.exists():
        return ""
    raw = path.read_text()
    # A draft still carrying the marker hasn't been reviewed, so it is no example to follow.
    unreviewed = rf"(?ms)^{re.escape(DOCS_DRAFT_MARKER)}\n## \[.*?(?=^## \[|\Z)"
    text = re.sub(unreviewed, "", raw)
    if not re.search(r"(?m)^## \[", text):
        text = raw.replace(f"{DOCS_DRAFT_MARKER}\n", "")
    headings = [match.start() for match in re.finditer(r"(?m)^## \[", text)]
    if len(headings) >= 2:
        return text[: headings[1]].rstrip()
    return text.strip()


def _docs_platform_release_section(component_versions: Dict[str, str]) -> str:
    """The release manifest, written by code instead of being guessed by the model."""
    lines = ["### Platform Release", "", "This release includes the following component versions:"]
    for component in DOCS_COMPONENT_ORDER:
        version = component_versions.get(component)
        if version:
            lines.append(f"- **{format_component_name(component)} {version}**")
    return "\n".join(lines)


def _docs_highlight_headings(component_changelogs: Dict[str, str]) -> List[str]:
    return [
        f"### {format_component_name(component)} Highlights"
        for component in DOCS_COMPONENT_ORDER
        if component_changelogs.get(component, "").strip()
    ]


def _docs_changelog_prompt(
    version: str,
    component_changelogs: Dict[str, str],
    style_reference: str,
    upgrade_notes: str = "",
    current: str = "",
) -> str:
    component_sections = []
    for component in DOCS_COMPONENT_ORDER:
        content = component_changelogs.get(component, "").strip()
        if content:
            component_sections.append(
                f"### {format_component_name(component)} changelog\n{content}"
            )

    highlight_headings = "\n".join(_docs_highlight_headings(component_changelogs))
    highlight_instruction = (
        f"Then one section per component, using exactly these headings:\n{highlight_headings}"
        if highlight_headings
        else "Then one `### Component Highlights` section."
    )
    self_hosting_instruction = (
        f"""
{DOCS_SELF_HOSTING_HEADING}
Last. Short bullets on what someone running their own deployment has to change or know, taken
from the upgrade steps below. Keep each step's facts as written: add no version numbers, values or
details the steps don't state. The caller adds the link to the full steps."""
        if upgrade_notes
        else ""
    )
    upgrade_steps = (
        f"\n\nUpgrade steps for self-hosted deployments:\n{upgrade_notes}" if upgrade_notes else ""
    )

    current_entry = (
        f"""

This is the current entry, which people have edited. Keep its text wherever the component changelogs
still support it. Change, add or remove only what they contradict, add or no longer say:
{current}"""
        if current
        else ""
    )

    return f"""You are drafting one entry for the Rhesis aggregated docs changelog.

Version: {version}

Use the component changelogs below as the source of truth. Do not invent features, dates, issue
numbers, or breaking changes. If a component changelog says something is a placeholder or TODO,
do not present it as a finished claim.

The caller writes the Platform Release section. Do not repeat it.

Write Markdown/MDX with exactly these sections, in this order:
### Summary
Two to four sentences describing the release as a whole.
### Breaking Changes
Only real breaking changes; omit the section if there are none.
### Featured Capabilities
Group related changes under bold short headings. Prefer user-visible capabilities over internal
refactors.
{highlight_instruction}
In these sections, leave out whatever a section above already says.{self_hosting_instruction}

Use only the component changelogs that are present. Do not add sections for components that were
not part of this release. Do not add a `## [version]` heading, a date, or a TODO comment.
Return only the body, with no preamble or code fence.
End every bullet with the pull requests it comes from, as the changelogs do: (#12, #34). They are
removed before publishing.

Existing docs changelog style reference:
{style_reference}

Component changelogs:
{chr(10).join(component_sections)}{upgrade_steps}{current_entry}
"""


CHANGE_NAME = re.compile(r"#\d+")
CITATION = re.compile(r"[ \t]*\((?:#\d+|[0-9a-f]{9})(?:, (?:#\d+|[0-9a-f]{9}))*\)")
BREAKING_HEADING = "### Breaking Changes"


def _match_changelogs(content: str, component_changelogs: Dict[str, str], review: List[str]) -> str:
    """Hold the docs entry to the changelogs by the pull requests both name, then drop the numbers.

    A breaking change the docs leave out is added as the changelog words it.
    """
    known = {name for notes in component_changelogs.values() for name in CHANGE_NAME.findall(notes)}
    for line in content.splitlines():
        unknown = [name for name in CHANGE_NAME.findall(line) if name not in known]
        if line.startswith("- ") and unknown:
            review.append(f"Not in the changelogs ({', '.join(unknown)}): {line[2:]}")

    sections = _sections(content)
    told = {
        name
        for heading, lines in sections
        if heading == BREAKING_HEADING
        for name in CHANGE_NAME.findall("\n".join(lines))
    }
    missing = [
        line
        for notes in component_changelogs.values()
        for heading, lines in _sections(notes)
        if heading == BREAKING_HEADING
        for line in lines
        if (names := CHANGE_NAME.findall(line)) and not told.intersection(names)
    ]
    if missing:
        review.append(f"{len(missing)} breaking changes were added from the changelogs.")
        if not any(heading == BREAKING_HEADING for heading, _ in sections):
            after = next((n for n, (h, _) in enumerate(sections) if h == "### Summary"), -1)
            sections.insert(after + 1, (BREAKING_HEADING, []))
        for heading, lines in sections:
            if heading == BREAKING_HEADING:
                lines += missing
        content = "\n\n".join(
            f"{heading}\n\n" + "\n".join(lines) if heading else "\n".join(lines)
            for heading, lines in sections
        )
    return CITATION.sub("", content)


def generate_docs_changelog_with_llm(
    api_key: str,
    version: str,
    component_changelogs: Dict[str, str],
    repo_root: Path,
    component_versions: Optional[Dict[str, str]] = None,
    upgrade_notes: str = "",
    current: str = "",
    review: Optional[List[str]] = None,
) -> Optional[str]:
    """Generate the body of the aggregated docs changelog entry.

    The caller supplies only the components that were released; the Platform Release manifest is
    added here from the versions, not generated by the model, and so is the link to the upgrade
    steps when `upgrade_notes` has any. `current` is the entry to update, if there is one. What the
    person reviewing it should look at is added to `review`.
    """
    if not api_key:
        warn("No Gemini API key; skipping docs changelog draft")
        return None
    if not any(content.strip() for content in component_changelogs.values()):
        warn("No component release notes for the docs changelog draft")
        return None

    prompt = _docs_changelog_prompt(
        version, component_changelogs, _docs_style_reference(repo_root), upgrade_notes, current
    )
    content = call_gemini_api(api_key, prompt)
    if content:
        content = call_gemini_api(
            api_key,
            f"""{prompt}

This entry was drafted from the instructions above. Check every statement in it against the
component changelogs and the upgrade steps: names, conditions, what is new and what changed. Correct
what they don't support, say each thing once, and return the whole entry in the same format.

{content}""",
        )
    if not content:
        warn("No docs changelog draft generated")
        return None

    content = content.strip()
    # Some models include the heading even when told not to; drop it so the caller owns the header.
    if content.startswith("## ["):
        _, separator, rest = content.partition("\n")
        content = rest.lstrip() if separator else ""
    if not content:
        return None
    content = _match_changelogs(content, component_changelogs, [] if review is None else review)
    # The model leaves out the blank line after a heading in some runs; past entries always have it.
    content = re.sub(r"(?m)^(### .+)\n(?=\S)", r"\1\n\n", _mdx_safe(content))
    if upgrade_notes:
        content = _with_self_hosting(content, version)

    return f"{_docs_platform_release_section(component_versions or {})}\n\n{content}"


def docs_placeholder_entry(
    component_versions: Dict[str, str], version: str, upgrade_notes: str = ""
) -> str:
    """A visible draft when the model cannot run, so the docs entry is never silently skipped."""
    entry = (
        f"{_docs_platform_release_section(component_versions)}\n\n"
        "### Summary\n\n"
        f"{placeholder_entry('docs changelog').strip()}"
    )
    return _with_self_hosting(entry, version) if upgrade_notes else entry


def docs_entry(repo_root: Path, version: str) -> str:
    """The docs entry a version already has, without its heading and fixed parts, or ""."""
    path = repo_root / DOCS_CHANGELOG
    lines = path.read_text().splitlines() if path.exists() else []
    bounds = _entry_bounds(lines, version)
    if bounds is None:
        return ""
    body = "\n".join(lines[bounds[0] + 1 : bounds[1]])
    body = body.replace(DOCS_DRAFT_MARKER, "").replace(
        DOCS_UPGRADE_LINK.format(version=version), ""
    )
    return "\n\n".join(
        f"{heading}\n\n" + "\n".join(section) if heading else "\n".join(section)
        for heading, section in _sections(body)
        if heading != PLATFORM_RELEASE_HEADING
    )


def update_docs_changelog(
    new_version: str,
    entry: str,
    repo_root: Path,
    dry_run: bool = False,
) -> bool:
    """Insert a draft entry above the newest docs section, replacing the version's own if any."""
    if not entry.strip():
        warn("Refusing to insert an empty docs changelog entry")
        return False

    path = repo_root / DOCS_CHANGELOG
    if not path.exists():
        warn(f"Docs changelog not found: {DOCS_CHANGELOG}")
        return False

    date = datetime.now().strftime("%Y-%m-%d")
    draft_lines = [
        DOCS_DRAFT_MARKER,
        f"## [{new_version}] - {date}",
        "",
        *entry.strip().splitlines(),
        "",
    ]

    if dry_run:
        info(f"Would insert docs changelog entry for v{new_version} in {DOCS_CHANGELOG}")
        return True

    lines = path.read_text().splitlines()
    if bounds := _entry_bounds(lines, new_version):
        start, end = bounds
        # The next entry's draft marker sits above its heading, inside this range.
        if end < len(lines) and lines[end - 1].strip() == DOCS_DRAFT_MARKER:
            end -= 1
        if start and lines[start - 1].strip() == DOCS_DRAFT_MARKER:
            start -= 1
        del lines[start:end]
    first_released = next(
        (
            index
            for index, line in enumerate(lines)
            if line.startswith("## [") and not line.startswith("## [Unreleased]")
        ),
        None,
    )
    # An unreviewed draft keeps its marker above its own heading, not above the new entry.
    if first_released and lines[first_released - 1].strip() == DOCS_DRAFT_MARKER:
        first_released -= 1

    if first_released is None:
        new_lines = [*lines, "", *draft_lines]
    else:
        new_lines = [*lines[:first_released], *draft_lines, *lines[first_released:]]

    path.write_text("\n".join(new_lines).rstrip() + "\n")
    success(f"Updated docs changelog: {DOCS_CHANGELOG}")
    return True
