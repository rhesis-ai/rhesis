from typing import ClassVar, Optional

from pydantic import BaseModel, model_validator

from rhesis.backend.app.schemas.affordances import WithPermittedActions


class KeptInFile(BaseModel):
    """The file that decides what a test set, a test or a metric says."""

    #: The normalised remote, or None for a repository without one.
    repo: Optional[str] = None
    path: str


class WithFileAffordances(WithPermittedActions):
    """``permitted_actions`` without the actions refused while the object is kept in a file.

    The same objects are refused by ``services/kept_in_file.py``.
    """

    #: The actions a file takes over.
    __file_actions__: ClassVar[tuple[str, ...]] = ()

    # Response-only: null for one that is edited on Rhesis.
    kept_in_file: Optional[KeptInFile] = None

    @model_validator(mode="after")
    def _leave_edits_to_the_file(self) -> "WithFileAffordances":
        if self.kept_in_file is not None:
            self.permitted_actions = [
                action for action in self.permitted_actions if action not in self.__file_actions__
            ]
        return self
