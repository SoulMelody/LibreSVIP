import contextlib
import hashlib
import importlib
import pathlib
import struct
from collections.abc import Mapping
from typing import Any

import cbor2
from construct import (
    Byte,
    Bytes,
    Const,
    GreedyBytes,
    Int16ul,
    Int64ul,
    Padding,
    Pointer,
    Prefixed,
    Struct,
    this,
)
from pydantic import Base64Bytes, Field, ValidationInfo, field_validator

from libresvip.core.compat import json
from libresvip.core.exceptions import UnsupportedProjectVersionError
from libresvip.model.base import BaseModel
from libresvip.utils.translation import gettext_lazy as _

from .options import AcepSerialization

ACEP3_MAGIC = b"ACEP3"
ACEP2_MAGIC = b"ACEP2"
ACEP2_FLAG = 0x01
CBOR_TAG_F64_ARRAY = 86  # RFC 8746: little-endian IEEE 754 binary64 typed array


def f64_cbor_tag(values: list[float]) -> cbor2.CBORTag:
    """Wrap floats as an RFC 8746 CBOR tag 86 (little-endian float64 array) tag."""
    return cbor2.CBORTag(
        CBOR_TAG_F64_ARRAY, struct.pack(f"<{len(values)}d", *values) if values else b""
    )


def _decode_f64_array(raw: bytes, _halt: bool) -> list[float]:
    return list(struct.unpack(f"<{len(raw) // 8}d", raw[: len(raw) // 8 * 8])) if raw else []


_CBOR_SEMANTIC_DECODERS: dict[int, Any] = {CBOR_TAG_F64_ARRAY: _decode_f64_array}


def loads_cbor(data: bytes) -> Any:
    return cbor2.loads(
        data,
        object_hook=_cbor_object_hook,
        semantic_decoders=_CBOR_SEMANTIC_DECODERS,
    )


def dumps_cbor(obj: Any) -> bytes:
    return cbor2.dumps(obj)


for zstd_backend in (
    "compression.zstd",
    "backports.zstd",
    "zstd",
    "pyzstd",
    "zstandard",
    "cramjam",
    "numcodecs.zstd",
):
    with contextlib.suppress(ImportError):
        zstd = importlib.import_module(zstd_backend)
        if zstd_backend == "cramjam":
            zstd = zstd.zstd
        ZSTD_AVAILABLE = True
        break
else:
    ZSTD_AVAILABLE = False


Acep2Header = Struct(
    "magic" / Const(ACEP2_MAGIC, Bytes(5)),
    "flags" / Const(ACEP2_FLAG, Byte),
    "header_size" / Int16ul,
    "content_offset" / Int64ul,
    "compressed_content_size" / Int64ul,
    "content_size" / Int64ul,
    "encrypted_metadata" / Prefixed(Int16ul, GreedyBytes),
    "metadata_flag" / Const(ACEP2_FLAG, Byte),
    "content_hash" / Bytes(16),
    "padding" / Padding(lambda this: this.content_offset - 51 - len(this.encrypted_metadata)),
)


Acep2File = Struct(
    "header" / Acep2Header,
    "compressed_content"
    / Pointer(
        this.header.content_offset,
        Bytes(this.header.compressed_content_size),
    ),
)


class AcepDebug(BaseModel):
    os: str = "windows"
    platform: str = "pc"
    version: str = "10"


class AcepFile(BaseModel):
    compress_method: str = Field(default="zstd", alias="compressMethod")
    debug_info: AcepDebug = Field(
        default_factory=AcepDebug,
        alias="debugInfo",
    )
    salt: str = ""
    version: int = Field(default=1000)
    content: Base64Bytes

    @field_validator("version")
    @classmethod
    def version_validator(cls, value: int, _info: ValidationInfo) -> int:
        if value < 1000:
            try:
                importlib.import_module("cryptography")
            except ImportError as exc:
                msg = _("Unsupported project version")
                raise UnsupportedProjectVersionError(msg) from exc
        return value


def _unpad_iso7816(data: bytes, block_size: int = 16) -> bytes:
    padding_len = len(data) - data.rfind(b"\x80")
    if padding_len < 1 or padding_len > min(block_size, len(data)):
        msg = "Invalid ISO/IEC 7816-4 padding"
        raise ValueError(msg)
    if padding_len > 1 and data[1 - padding_len :] != b"\x00" * (padding_len - 1):
        msg = "Invalid ISO/IEC 7816-4 padding"
        raise ValueError(msg)
    return data[:-padding_len]


def _decrypt_acep_aes_cbc(content: bytes, key: bytes, iv: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    cipher = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    decrypted = cipher.update(content) + cipher.finalize()
    if decrypted.endswith(b"\x00"):
        return _unpad_iso7816(decrypted)
    return decrypted


def decrypt_acep_content_v1(content: bytes) -> bytes:
    key_bytes = b"11956722077380335572"
    iv_bytes = b"1103392056537578664"
    key = hashlib.sha256(key_bytes).digest()
    iv = hashlib.md5(iv_bytes).digest()
    return _decrypt_acep_aes_cbc(content, key, iv)


def decrypt_acep_content_v2(content: bytes, salt: str) -> bytes:
    iv_bytes = str(int(salt[33:], 16) & 0x49A23B22DD28F042).encode()
    iv = hashlib.md5(iv_bytes).digest()
    key = b"\xb7\x4b\x57\x57\x5f\xb1\x4f\xc7\xec\xa9\x9c\x8b\x82\x53\x10\xfc\x4a\x33\x7b\x83\x7b\x12\x83\xe9\x0e\xe0\xef\x02\x20\x1c\x91\x12"
    return _decrypt_acep_aes_cbc(content, key, iv)


def _clean_cbor_list(values: list[Any]) -> list[Any]:
    return [
        None
        if item is cbor2.undefined
        else _clean_cbor_list(item)
        if isinstance(item, list)
        else item
        for item in values
    ]


def _cbor_object_hook(value: Mapping[Any, Any], _halt: bool) -> Mapping[Any, Any]:
    result = {}
    for key, item in value.items():
        if item is cbor2.undefined:
            continue
        result[key] = _clean_cbor_list(item) if isinstance(item, list) else item
    return result


def _zstd_decompress_bytes(data: bytes) -> bytes:
    decompressed = zstd.decompress(data)
    return decompressed if isinstance(decompressed, bytes) else bytes(decompressed)


def _zstd_compress_bytes(data: bytes) -> bytes:
    compressed = zstd.compress(data)
    return compressed if isinstance(compressed, bytes) else bytes(compressed)


def _decode_acep3_container(content: bytes, start: int) -> dict[str, Any]:
    if len(content) < start + 20:
        msg = _("ACEP3 header is cut short")
        raise ValueError(msg)
    magic, version = content[start : start + 5], content[start + 5]
    if magic != ACEP3_MAGIC or version != 1:
        msg = _("Unsupported ACEP3 container version")
        raise UnsupportedProjectVersionError(msg)
    plain_len, encrypted_len, index_len = struct.unpack_from("<III", content, start + 8)
    plain_start = start + 20
    encrypted_start = plain_start + plain_len
    index_start = encrypted_start + encrypted_len
    data_start = index_start + index_len
    if data_start > len(content):
        msg = _("ACEP3 metadata blocks run past the end of the file")
        raise ValueError(msg)
    loads_cbor(content[plain_start:encrypted_start])
    index = loads_cbor(content[index_start:data_start])
    sections: dict[str, Any] = {}
    for entry in index:
        if not isinstance(entry, Mapping):
            continue
        offset = int(entry["offset"])
        stored_size = int(entry["storedSize"])
        compressed = content[data_start + offset : data_start + offset + stored_size]
        compression = entry.get("compression", "zstd")
        raw = _zstd_decompress_bytes(compressed) if compression == "zstd" else compressed
        sections[str(entry["name"])] = loads_cbor(raw)
    project_section = dict(sections.get("project") or {})
    project_section["version"] = 10
    track_entries = [k for k in sections if k.startswith("track/") and k[6:].isdigit()]
    tracks = [sections[key] for key in sorted(track_entries, key=lambda k: int(k[6:]))]
    project_section["tracks"] = tracks
    if "master" not in project_section:
        for t in tracks:
            if isinstance(t, dict) and t.get("type") == "master":
                project_section["master"] = t
                break
    return project_section


def decompress_ace_studio_project(src: pathlib.Path) -> dict[str, Any]:
    content = src.read_bytes()
    if content[:5] == ACEP3_MAGIC:
        return _decode_acep3_container(content, 0)
    elif content[:5] == ACEP2_MAGIC:
        result = Acep2File.parse(content)
        decompressed = _zstd_decompress_bytes(result.compressed_content)
        # ACE Studio 2.3.0 wraps ACEP3 with an ACEP2 outer header holding a
        # `acep3-requires-newer-studio` placeholder; the real ACEP3 container is
        # embedded between the ACEP2 header and content_offset.
        if b"acep3-requires-newer-studio" in decompressed:
            embedded_acep3 = content.find(ACEP3_MAGIC, 0, result.header.content_offset)
            if embedded_acep3 >= 0:
                return _decode_acep3_container(content, embedded_acep3)
        return dict(loads_cbor(decompressed))
    else:
        acep_file = AcepFile.model_validate_json(content.decode("utf-8"))
        if acep_file.version == 1:
            content = decrypt_acep_content_v1(acep_file.content)
        elif acep_file.version == 2:
            content = decrypt_acep_content_v2(acep_file.content, acep_file.salt)
        else:
            content = acep_file.content
        decompressed = zstd.decompress(content)
        if not isinstance(decompressed, bytes):
            decompressed = bytes(decompressed)
        return json.loads(decompressed)


def compress_acep3_container(
    project_section: dict[str, Any],
    track_sections: list[dict[str, Any]],
    target: pathlib.Path,
) -> None:
    manifest = {
        "writer": {"application": "ACE Studio", "build": "25440", "version": "2.3.0"},
        "kind": "ace-project",
        "features": {
            "required": ["base", "track-sections"],
            "known": ["base", "track-sections"],
            "discardable": [],
            "additive": [],
        },
    }
    plain_bytes = dumps_cbor(manifest)
    entries: list[dict[str, Any]] = []
    blobs: list[bytes] = []
    offset = 0

    def add_section(name: str, payload: dict[str, Any], feature: str | None = None) -> None:
        nonlocal offset
        raw = dumps_cbor(payload)
        compressed = _zstd_compress_bytes(raw)
        entry: dict[str, Any] = {
            "name": name,
            "compression": "zstd",
            "storedSize": len(compressed),
            "size": len(raw),
            "offset": offset,
        }
        if feature is not None:
            entry["feature"] = feature
        entries.append(entry)
        blobs.append(compressed)
        offset += len(compressed)

    tracks = track_sections or project_section.get("tracks", [])
    project_payload = {**project_section, "tracks": []}
    add_section("project", project_payload)
    for i, section in enumerate(tracks):
        add_section(f"track/{i}", section, feature="track-sections")
    index_bytes = dumps_cbor(entries)
    header = (
        ACEP3_MAGIC
        + b"\x01\x00\x00"
        + struct.pack("<III", len(plain_bytes), 0, len(index_bytes))
        + plain_bytes
        + index_bytes
    )
    target.write_bytes(header + b"".join(blobs))


def compress_ace_studio_project(
    src: dict[str, Any], target: pathlib.Path, serialization: AcepSerialization
) -> None:
    if serialization == AcepSerialization.ACEP3:
        tracks = src.get("tracks")
        if not isinstance(tracks, list):
            msg = "ACEP3 serialization requires tracks generated by AceGenerator"
            raise ValueError(msg)
        compress_acep3_container(src, tracks, target)
        return
    elif serialization == AcepSerialization.JSON:
        raw_content = json.dumps(src).encode()
        compressed = zstd.compress(raw_content)
        if not isinstance(compressed, bytes):
            compressed = bytes(compressed)
        acep_file = AcepFile.model_construct(content=compressed)
        content = json.dumps(
            acep_file.model_dump(mode="json", by_alias=True),
            separators=(",", ":"),
        ).encode("utf-8")
    else:
        raw_content = dumps_cbor(src)
        content_size = len(raw_content)
        compressed = zstd.compress(raw_content)
        if not isinstance(compressed, bytes):
            compressed = bytes(compressed)
        compressed_content_size = len(compressed)
        content = Acep2File.build(
            {
                "header": {
                    "header_size": 0,
                    "content_offset": 192,
                    "compressed_content_size": compressed_content_size,
                    "content_size": content_size,
                    "encrypted_metadata": b"\x00" * 138,
                    "content_hash": b"\x00" * 16,
                },
                "compressed_content": compressed,
            }
        )
    target.write_bytes(content)
