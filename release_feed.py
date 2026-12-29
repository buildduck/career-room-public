"""Pure, offline validation/selection for career-room-release-index/1.

Public API (no network, files, installation changes, or operational keys)::

    # keys maps key IDs to base64(raw 32-byte Ed25519 public keys).
    index = verify_index(raw, signature_raw, keys=keys,
                         repository="example/career-room", previous=previous)
    # Persist the *exact raw bytes* hash separately from the signed JSON:
    previous = dict(index, _sha256=hashlib.sha256(raw).hexdigest())
    result = select_release(index, installed=runtime_metadata, kind="skill",
                            system="darwin", arch="arm64", trusted_keys=keys)

verify_index returns the original JSON schema, without verification metadata.
previous must be a previously verified index/checkpoint; index_sequence alone
prevents rollback, and _sha256 additionally prevents same-sequence equivocation.
Legacy checkpoints may use sha256 instead. now is an aware datetime (UTC by
default); publication/expiration checks allow five minutes of clock skew.
Known revocations cannot be removed by a later index.

The detached sidecar is {"signatures": [{"key_id": "example-key",
"signature": "<base64 Ed25519 signature over ALL original UTF-8 bytes>"}]}.
At least one locally trusted, non-revoked signer must verify. Unknown signers
allow old/new dual signatures; they never grant trust to a package key. Feed
versions use stable MAJOR.MINOR.PATCH, matching signed-ZIP v1. Artifact names
are CareerRoom-skill-update.zip or CareerRoom-{macos|windows}-{arch}-update.zip.

installed supplies version, sequence, data_schema, and optionally
updater_version/contract_version (both default to this updater's version 1).
trusted_keys is a mapping of package key IDs or a set/iterable of those IDs.
select_release requires a verified index and returns exactly available,
reason_code, message. Codes: available, up_to_date, unsupported_platform,
incompatible, withdrawn, key_transition_required. A known-key bridge still
uses available, with a transition message. Exceptions are FeedError(ValueError)
with a machine-readable code and a safe Korean message.
"""

import base64
import binascii
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
import json
import re

FORMAT = "career-room-release-index/1"
CLOCK_SKEW = timedelta(minutes=5)
MAX_INDEX_BYTES = 8 * 1024 * 1024
MAX_SIGNATURE_BYTES = 16 * 1024
MAX_PACKAGE_BYTES = 512 * 1024 * 1024
MAX_SIGNATURES = 32
_INDEX_FIELDS = {"format", "repository", "channel", "index_sequence",
                 "published_at", "expires_at", "releases",
                 "withdrawn_release_ids", "revoked_key_ids"}
_RELEASE_FIELDS = {"version", "release_id", "sequence", "summary", "artifacts"}
_ARTIFACT_FIELDS = {"kind", "platform", "arch", "name", "url", "size", "sha256",
                    "signing_key_id", "min_updater", "data_schema",
                    "read_schema_min", "read_schema_max", "contract_version"}
_ID = re.compile(r"[A-Za-z0-9._-]{1,100}\Z")
_REPOSITORY = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")
_VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
                  r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)\Z")


class FeedError(ValueError):
    """Feed failure whose code is stable and whose message contains no input."""

    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def _invalid():
    raise FeedError("invalid_index", "업데이트 목록 형식이 올바르지 않아요.")


def canonical_bytes(value) -> bytes:
    """Deterministic UTF-8 JSON for publishing; signatures verify original bytes."""
    def check(item):
        if isinstance(item, dict):
            if any(type(key) is not str for key in item):
                _invalid()
            for child in item.values():
                check(child)
        elif isinstance(item, (list, tuple)):
            for child in item:
                check(child)
        elif item is not None and type(item) not in (str, int, float, bool):
            _invalid()
    try:
        check(value)
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, UnicodeError, RecursionError):
        _invalid()


def _json(raw, maximum):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                _invalid()
            result[key] = value
        return result

    def reject_constant(value):
        _invalid()

    try:
        if isinstance(raw, str):
            raw = raw.encode("utf-8")
        if not isinstance(raw, bytes) or not raw or len(raw) > maximum:
            _invalid()
        # Decode explicitly: json.loads(bytes) would also accept UTF-16/32.
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                           parse_constant=reject_constant)
        # Reject escaped lone surrogates as well as nonfinite exponent values.
        canonical_bytes(value)
        return value, raw
    except (ValueError, TypeError, UnicodeError, RecursionError):
        _invalid()


def _fields(value, fields):
    if not isinstance(value, dict) or set(value) != fields:
        _invalid()


def _positive(value, *, zero=False):
    if type(value) is not int or value < (0 if zero else 1):
        _invalid()
    return value


def _identifier(value):
    if not isinstance(value, str) or not _ID.fullmatch(value) or value in (".", ".."):
        _invalid()
    return value


def _version(value):
    if not isinstance(value, str) or len(value) > 100 or not _VERSION.fullmatch(value):
        _invalid()
    return tuple(map(int, value.split(".")))


def _time(value):
    if not isinstance(value, str) or not _UTC.fullmatch(value):
        _invalid()
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        _invalid()


def _ids(value):
    if not isinstance(value, list):
        _invalid()
    result = set()
    for item in value:
        item = _identifier(item)
        if item in result:
            _invalid()
        result.add(item)
    return result


def _artifact(value, repository, version):
    _fields(value, _ARTIFACT_FIELDS)
    kind, system, arch = value["kind"], value["platform"], value["arch"]
    if kind == "skill" and system == "any" and arch == "any":
        name = "CareerRoom-skill-update.zip"
    elif kind == "app" and system in ("darwin", "win32") and arch in ("arm64", "x86_64"):
        name = "CareerRoom-{}-{}-update.zip".format(
            "macos" if system == "darwin" else "windows", arch)
    else:
        _invalid()
    # Exact equality rejects hosts, credentials, ports, query/fragment,
    # percent escapes, traversal, backslashes and noncanonical tag/file paths.
    url = f"https://github.com/{repository}/releases/download/v{version}/{name}"
    if value["name"] != name or value["url"] != url:
        raise FeedError("repository_mismatch", "업데이트 파일의 공식 저장소·경로가 일치하지 않아요.")
    if _positive(value["size"]) > MAX_PACKAGE_BYTES:
        _invalid()
    if not isinstance(value["sha256"], str) or not _SHA256.fullmatch(value["sha256"]):
        _invalid()
    _identifier(value["signing_key_id"])
    for field in ("min_updater", "data_schema", "read_schema_min", "read_schema_max", "contract_version"):
        _positive(value[field])
    if not value["read_schema_min"] <= value["data_schema"] <= value["read_schema_max"]:
        _invalid()
    return kind, system, arch


def _index(value, repository):
    _fields(value, _INDEX_FIELDS)
    if not isinstance(repository, str) or not _REPOSITORY.fullmatch(repository):
        _invalid()
    if value["repository"] != repository:
        raise FeedError("repository_mismatch", "요청한 공식 저장소의 업데이트 목록이 아니에요.")
    if value["format"] != FORMAT or value["channel"] != "stable":
        _invalid()
    _positive(value["index_sequence"])
    published, expires = _time(value["published_at"]), _time(value["expires_at"])
    if expires <= published:
        _invalid()
    _ids(value["withdrawn_release_ids"])
    _ids(value["revoked_key_ids"])
    releases = value["releases"]
    if not isinstance(releases, list):
        _invalid()
    versions, identities, sequences = set(), set(), set()
    for item in releases:
        _fields(item, _RELEASE_FIELDS)
        version = _version(item["version"])
        identity = _identifier(item["release_id"])
        sequence = _positive(item["sequence"])
        if version in versions or identity in identities or sequence in sequences:
            _invalid()
        versions.add(version)
        identities.add(identity)
        sequences.add(sequence)
        if not isinstance(item["summary"], str) or len(item["summary"]) > 10000:
            _invalid()
        if not isinstance(item["artifacts"], list) or not item["artifacts"]:
            _invalid()
        targets = set()
        for artifact in item["artifacts"]:
            target = _artifact(artifact, repository, item["version"])
            if target in targets:
                _invalid()
            targets.add(target)
    return published, expires


def _base64(value, length):
    if not isinstance(value, str):
        raise ValueError()
    raw = base64.b64decode(value, validate=True)
    if len(raw) != length or base64.b64encode(raw).decode("ascii") != value:
        raise ValueError()
    return raw


def _public_keys(keys):
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        raise FeedError("dependency_missing", "업데이트 서명 검증에 cryptography가 필요해요. 기존 자료 조회·작성은 계속 사용할 수 있어요.") from None
    if not isinstance(keys, Mapping):
        _invalid()
    result = {}
    for key_id, value in keys.items():
        _identifier(key_id)
        try:
            raw = _base64(value, 32)
            result[key_id] = Ed25519PublicKey.from_public_bytes(raw)
        except (ValueError, TypeError, binascii.Error):
            raise FeedError("signature_invalid", "로컬의 업데이트 공개키 형식이 올바르지 않아요.") from None
    return result


def _signatures(raw):
    sidecar, _ = _json(raw, MAX_SIGNATURE_BYTES)
    _fields(sidecar, {"signatures"})
    signatures = sidecar["signatures"]
    if not isinstance(signatures, list) or not 1 <= len(signatures) <= MAX_SIGNATURES:
        _invalid()
    result, key_ids, signature_values = [], set(), set()
    for entry in signatures:
        _fields(entry, {"key_id", "signature"})
        key_id = _identifier(entry["key_id"])
        try:
            signature = _base64(entry["signature"], 64)
        except (ValueError, TypeError, binascii.Error):
            raise FeedError("signature_invalid", "업데이트 목록의 서명 형식이 올바르지 않아요.") from None
        if key_id in key_ids or signature in signature_values:
            _invalid()
        key_ids.add(key_id)
        signature_values.add(signature)
        result.append((key_id, signature))
    return result


def verify_index(raw, signature_raw, *, keys, repository, previous=None, now=None) -> dict:
    """Authenticate exact UTF-8 bytes, schema, repository, freshness and rollback.

    FeedError codes: invalid_index, repository_mismatch, signature_invalid,
    revoked, expired, rollback, dependency_missing. Unknown or invalid additional signatures cannot
    authorize a feed; one valid trusted non-revoked signature is sufficient.
    """
    try:
        from cryptography.exceptions import InvalidSignature
    except ImportError:
        raise FeedError("dependency_missing", "업데이트 서명 검증에 cryptography가 필요해요. 기존 자료 조회·작성은 계속 사용할 수 있어요.") from None
    index, original = _json(raw, MAX_INDEX_BYTES)
    signatures, public_keys = _signatures(signature_raw), _public_keys(keys)
    verified = set()
    for key_id, signature in signatures:
        if key_id not in public_keys:
            continue
        try:
            public_keys[key_id].verify(signature, original)
            verified.add(key_id)
        except InvalidSignature:
            continue
    if not verified:
        raise FeedError("signature_invalid", "신뢰하는 공개키로 업데이트 목록의 서명을 확인할 수 없어요.")
    published, expires = _index(index, repository)
    if previous is not None and not isinstance(previous, dict):
        _invalid()
    previous_revoked = _ids(previous.get("revoked_key_ids", [])) if previous is not None else set()
    revoked = set(index["revoked_key_ids"])
    if not previous_revoked.issubset(revoked):
        raise FeedError("revoked", "이미 철회된 업데이트 서명키는 다시 신뢰할 수 없어요.")
    if not verified.difference(revoked):
        raise FeedError("revoked", "이 목록을 서명한 신뢰키가 철회되었어요. 새 공개키가 포함된 전환 버전이 필요해요.")
    current = datetime.now(timezone.utc) if now is None else now
    if not isinstance(current, datetime) or current.tzinfo is None or current.utcoffset() is None:
        _invalid()
    if published > current + CLOCK_SKEW:
        raise FeedError("invalid_index", "업데이트 목록의 발행 시각이 현재보다 너무 늦어요.")
    if expires <= current - CLOCK_SKEW:
        raise FeedError("expired", "업데이트 목록의 유효기간이 지났어요. 새 목록을 받아 주세요.")
    if previous is not None:
        sequence = _positive(previous.get("index_sequence"))
        if previous.get("repository", repository) != repository:
            raise FeedError("repository_mismatch", "저장된 업데이트 목록의 저장소가 일치하지 않아요.")
        if index["index_sequence"] < sequence:
            raise FeedError("rollback", "저장된 목록보다 이전 순번의 업데이트 목록은 사용할 수 없어요.")
        digests = [previous[key] for key in ("_sha256", "sha256") if key in previous]
        if any(not isinstance(digest, str) or not _SHA256.fullmatch(digest) for digest in digests):
            _invalid()
        if len(set(digests)) > 1:
            _invalid()
        if index["index_sequence"] == sequence and digests:
            import hashlib
            if digests[0] != hashlib.sha256(original).hexdigest():
                raise FeedError("rollback", "같은 목록 순번의 내용이 변경되었어요. 새 목록 순번이 필요해요.")
        if "published_at" in previous and published < _time(previous["published_at"]):
            raise FeedError("rollback", "저장된 목록보다 발행 시각이 이전인 목록은 사용할 수 없어요.")
    return index


def _result(code, message, available=None):
    return {"available": available, "reason_code": code, "message": message}


def select_release(index, *, installed, kind, system, arch, trusted_keys) -> dict:
    """Select the newest compatible higher version AND higher release sequence.

    Search every release, not just the latest one: an older known-key candidate
    can bridge to a latest release whose package signer is not trusted yet.
    This never imports or trusts keys advertised by the feed.
    """
    if not isinstance(index, dict):
        _invalid()
    _index(index, index.get("repository"))
    if kind not in ("app", "skill") or system not in ("darwin", "win32") or arch not in ("arm64", "x86_64"):
        return _result("unsupported_platform", "이 운영체제·아키텍처용 자동 업데이트는 지원하지 않아요.")
    if not isinstance(installed, dict):
        _invalid()
    current_version = _version(installed.get("version"))
    current_sequence = _positive(installed.get("sequence"), zero=True)
    data_schema = _positive(installed.get("data_schema"))
    updater = _positive(installed.get("updater_version", 1))
    contract = _positive(installed.get("contract_version", 1))
    for field in ("release_id", "signing_key_id"):
        if field in installed:
            _identifier(installed[field])
    if "kind" in installed and installed["kind"] != kind:
        return _result("incompatible", "현재 설치 방식과 다른 종류의 업데이트는 적용할 수 없어요.")
    if isinstance(trusted_keys, (str, bytes)):
        _invalid()
    try:
        trusted = {_identifier(key) for key in trusted_keys}
    except TypeError:
        _invalid()
    withdrawn, revoked = set(index["withdrawn_release_ids"]), set(index["revoked_key_ids"])
    newer = sorted((item for item in index["releases"] if _version(item["version"]) > current_version),
                   key=lambda item: _version(item["version"]), reverse=True)
    blockers = set()
    for release in newer:
        if release["release_id"] in withdrawn:
            blockers.add("withdrawn")
            continue
        artifact = next((item for item in release["artifacts"]
                         if item["kind"] == kind
                         and item["platform"] == ("any" if kind == "skill" else system)
                         and item["arch"] == ("any" if kind == "skill" else arch)), None)
        if artifact is None:
            blockers.add("unsupported_platform")
            continue
        if artifact["signing_key_id"] in revoked:
            blockers.add("withdrawn")
            continue
        if (release["sequence"] <= current_sequence or artifact["min_updater"] > updater
                or artifact["contract_version"] != contract or artifact["data_schema"] != data_schema
                or not artifact["read_schema_min"] <= data_schema <= artifact["read_schema_max"]):
            blockers.add("incompatible")
            continue
        if artifact["signing_key_id"] not in trusted:
            blockers.add("key_transition_required")
            continue
        available = dict(artifact, **{field: release[field] for field in
                                     ("version", "release_id", "sequence", "summary")},
                         index_sequence=index["index_sequence"])
        message = ("새 서명키로 전환하기 위해 현재 신뢰키로 확인할 수 있는 업데이트를 먼저 설치해 주세요."
                   if "key_transition_required" in blockers else "설치할 수 있는 새 업데이트가 있어요.")
        return _result("available", message, available)
    if "key_transition_required" in blockers:
        return _result("key_transition_required", "새 업데이트의 서명키를 아직 신뢰하지 않아요. 현재 키로 검증할 전환 버전이 필요해요.")
    if "incompatible" in blockers:
        return _result("incompatible", "현재 자료 형식·업데이트 도구와 호환되는 새 버전이 없어요.")
    if ("withdrawn" in blockers or installed.get("release_id") in withdrawn
            or installed.get("signing_key_id") in revoked):
        return _result("withdrawn", "배포 또는 서명키가 철회되어 설치할 수 있는 업데이트가 없어요.")
    if "unsupported_platform" in blockers:
        return _result("unsupported_platform", "새 목록에 이 설치 방식·운영체제·아키텍처용 업데이트 파일이 없어요.")
    return _result("up_to_date", "현재 버전보다 높은 호환 업데이트가 없어요.")
