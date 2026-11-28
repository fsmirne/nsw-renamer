from pathlib import Path

from .cnmt import ContentMeta, parse_cnmt
from .crypto import ecb_decrypt
from .errors import NswRenamerError
from .keys import Keys
from .nacp import parse_nacp_name
from .nca import ContentType, Nca
from .nup import read_nup_title_info
from .pfs0 import read_pfs0
from .romfs import find_file
from .source import FileSource, Slice
from .ticket import parse_ticket
from .title import TitleInfo, select_primary
from .xci import read_xci_secure_partition

ENCRYPTED_EXTENSIONS = (".nsp", ".xci")
SUPPORTED_EXTENSIONS = (*ENCRYPTED_EXTENSIONS, ".nup")


def read_title_info(path: Path, keys: Keys | None) -> TitleInfo:
    """Read an .nsp, .xci or .nup. A package holding a base game plus updates for it is described as the base game at the newest update's version. Keys are only needed for .nsp/.xci."""
    extension = path.suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise NswRenamerError(f"unsupported file type '{extension}' (expected {', '.join(SUPPORTED_EXTENSIONS)})")
    with path.open("rb") as file:
        source = FileSource(file)
        if extension == ".nup":
            return read_nup_title_info(source)
        if keys is None:
            raise NswRenamerError("prod.keys not found; pass --keys (needed for .nsp/.xci)")
        return _read_encrypted_title_info(read_xci_secure_partition(source) if extension == ".xci" else read_pfs0(source), keys)


def _read_encrypted_title_info(container: dict[str, Slice], keys: Keys) -> TitleInfo:
    files = {name.lower(): entry for name, entry in container.items()}
    encrypted_title_keys = {ticket.rights_id: ticket.encrypted_title_key for ticket in (parse_ticket(entry.read_all()) for name, entry in files.items() if name.endswith(".tik"))}
    ncas = {name: Nca(entry, keys.header_key) for name, entry in files.items() if name.endswith(".nca")}
    metas = [_read_cnmt(nca, keys, encrypted_title_keys) for nca in ncas.values() if nca.content_type == ContentType.META]
    if not metas:
        raise NswRenamerError("no content meta (.cnmt) NCA found")
    primary, version = select_primary(metas)
    name = _read_nacp_name(_control_nca(ncas, primary), keys, encrypted_title_keys) if primary.control_content_id else None
    return TitleInfo(primary.title_id, version, primary.type, primary.application_id, name)


def _control_nca(ncas: dict[str, Nca], meta: ContentMeta) -> Nca:
    name = f"{meta.control_content_id.hex()}.nca"
    if name not in ncas:
        raise NswRenamerError(f"control NCA {name} listed in the content meta is missing from the package")
    return ncas[name]


def _content_key(nca: Nca, keys: Keys, encrypted_title_keys: dict[bytes, bytes]) -> bytes:
    if not nca.uses_title_key:
        return nca.decrypt_key_area(keys.key_area_key(nca.master_key_revision, nca.key_area_index))[2]
    if nca.rights_id in encrypted_title_keys:
        return ecb_decrypt(keys.titlekek(nca.master_key_revision), encrypted_title_keys[nca.rights_id])
    title_key = keys.title_key(nca.rights_id)
    if title_key is None:
        raise NswRenamerError(f"no ticket in package and no title.keys entry for rights ID {nca.rights_id.hex()}")
    return title_key


def _read_cnmt(nca: Nca, keys: Keys, encrypted_title_keys: dict[bytes, bytes]) -> ContentMeta:
    entries = [entry for name, entry in nca.section(0, _content_key(nca, keys, encrypted_title_keys)).pfs0().items() if name.endswith(".cnmt")]
    if len(entries) != 1:
        raise NswRenamerError(f"expected one .cnmt in the meta NCA, found {len(entries)}")
    return parse_cnmt(entries[0].read_all())


def _read_nacp_name(nca: Nca, keys: Keys, encrypted_title_keys: dict[bytes, bytes]) -> str:
    romfs = nca.section(0, _content_key(nca, keys, encrypted_title_keys)).romfs()
    return parse_nacp_name(find_file(romfs, "control.nacp").read_all())
