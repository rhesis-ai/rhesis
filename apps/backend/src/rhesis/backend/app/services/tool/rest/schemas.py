"""Shared data types for REST source implementations."""

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class SkippedItem:
    """A subpage or database the import came across but left out."""

    title: str
    reason: str
    url: str


@dataclass
class FetchedSource:
    """A single source fetched from an external tool.

    Returned by NotionRestClient.fetch_all() and GitHubRestClient.fetch_all().
    """

    id: str
    title: str
    content: str
    url: Optional[str] = None
    skipped: List[SkippedItem] = field(default_factory=list)


#: Text of the link an issue carries back to its task.
TASK_LINK_TEXT = "Open the task in Rhesis"


@dataclass
class IssueDestination:
    """A team, repository or project that issues can be created in."""

    id: str
    name: str
