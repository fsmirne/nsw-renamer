from dataclasses import dataclass
from typing import Protocol, TypeVar

from .cnmt import MetaType
from .errors import NswRenamerError


@dataclass(frozen=True)
class TitleInfo:
    title_id: int
    version: int  # for a base game bundled with its update(s): the highest bundled update version
    type: MetaType
    application_id: int
    name: str | None  # from control.nacp (NUP: or its title record); None when the package carries no name, e.g. add-on content


class Title(Protocol):
    title_id: int
    version: int
    type: MetaType
    application_id: int


T = TypeVar("T", bound=Title)


def select_primary(titles: list[T]) -> tuple[T, int]:
    """One title: itself. Several: the single base game, versioned by the newest of its bundled updates; other bundled content is ignored."""
    if len(titles) == 1:
        return titles[0], titles[0].version
    applications = [title for title in titles if title.type is MetaType.APPLICATION]
    if len(applications) != 1:
        raise NswRenamerError(f"package holds {len(titles)} titles with {len(applications)} base games; cannot pick one to name it after")
    application = applications[0]
    patch_versions = [title.version for title in titles if title.type is MetaType.PATCH and title.application_id == application.title_id]
    return application, max([application.version, *patch_versions])
