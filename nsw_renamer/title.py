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


def _switch2_edition_pair(applications: list[T]) -> tuple[T, T] | None:
    """If applications is a Switch 2 Edition (...001) bundled with its matching base (...000), return (edition, base)."""
    if len(applications) != 2:
        return None
    a, b = applications
    if (a.title_id & 0x00FFFFFFFFFFF000) != (b.title_id & 0x00FFFFFFFFFFF000):
        return None
    by_low = {a.title_id & 0xFFF: a, b.title_id & 0xFFF: b}
    return (by_low[0x001], by_low[0x000]) if 0x001 in by_low and 0x000 in by_low else None


def select_primary(titles: list[T]) -> tuple[T, int]:
    """One title: itself. Several: the single base game (or Switch 2 Edition overlay when bundled with its ...000 base), versioned by the newest of its bundled updates; other bundled content is ignored."""
    if len(titles) == 1:
        return titles[0], titles[0].version
    applications = [title for title in titles if title.type is MetaType.APPLICATION]
    if len(applications) == 1:
        application, app_ids, base_versions = applications[0], {applications[0].title_id}, [applications[0].version]
    elif (pair := _switch2_edition_pair(applications)) is not None:
        edition, base = pair
        application, app_ids, base_versions = edition, {edition.title_id, base.title_id}, [edition.version, base.version]
    else:
        raise NswRenamerError(f"package holds {len(titles)} titles with {len(applications)} base games; cannot pick one to name it after")
    patch_versions = [title.version for title in titles if title.type is MetaType.PATCH and title.application_id in app_ids]
    return application, max([*base_versions, *patch_versions])
