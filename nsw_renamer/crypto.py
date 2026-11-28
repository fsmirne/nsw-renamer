from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


def xts_decrypt(key: bytes, data: bytes, sector_size: int) -> bytes:
    """AES-XTS with Nintendo's tweak: the sector index encoded big-endian (standard XTS uses little-endian)."""
    out = bytearray()
    for sector, start in enumerate(range(0, len(data), sector_size)):
        decryptor = Cipher(algorithms.AES(key), modes.XTS(sector.to_bytes(16, "big"))).decryptor()
        out += decryptor.update(data[start:start + sector_size]) + decryptor.finalize()
    return bytes(out)


def ecb_decrypt(key: bytes, data: bytes) -> bytes:
    decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    return decryptor.update(data) + decryptor.finalize()


def ctr_decrypt(key: bytes, counter: bytes, data: bytes) -> bytes:
    decryptor = Cipher(algorithms.AES(key), modes.CTR(counter)).decryptor()
    return decryptor.update(data) + decryptor.finalize()
