"""Offline feed contracts using fixed synthetic signing seeds and no user data."""

import base64
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import subprocess
import sys
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import release_feed as feed


REPOSITORY = "example/career-room"
NOW = datetime(2026, 10, 17, 12, 0, tzinfo=timezone.utc)
INSTALLED = {"version": "0.12.2", "release_id": "example-12002", "sequence": 12002,
             "data_schema": 1, "updater_version": 1, "contract_version": 1}
_MISSING = object()


def timestamp(value):
    return value.isoformat().replace("+00:00", "Z")


def artifact(version="0.12.3", *, kind="skill", system="any", arch="any", key="example-old"):
    name = ("CareerRoom-skill-update.zip" if kind == "skill" else
            "CareerRoom-{}-{}-update.zip".format("macos" if system == "darwin" else "windows", arch))
    return {"kind": kind, "platform": system, "arch": arch, "name": name,
            "url": f"https://github.com/{REPOSITORY}/releases/download/v{version}/{name}",
            "size": 1234, "sha256": hashlib.sha256(b"synthetic-package-only").hexdigest(),
            "signing_key_id": key, "min_updater": 1, "data_schema": 1,
            "read_schema_min": 1, "read_schema_max": 1, "contract_version": 1}


def release(version="0.12.3", sequence=12003, *, key="example-old", targets=None):
    if targets is None:
        targets = [("skill", "any", "any"), ("app", "darwin", "arm64"),
                   ("app", "darwin", "x86_64"), ("app", "win32", "arm64"),
                   ("app", "win32", "x86_64")]
    return {"version": version, "release_id": f"example-{sequence}", "sequence": sequence,
            "summary": "합성 업데이트 안내",
            "artifacts": [artifact(version, kind=kind, system=system, arch=arch, key=key)
                          for kind, system, arch in targets]}


def index():
    return {"format": "career-room-release-index/1", "repository": REPOSITORY,
            "channel": "stable", "index_sequence": 7,
            "published_at": timestamp(NOW - timedelta(hours=1)),
            "expires_at": timestamp(NOW + timedelta(days=1)),
            "releases": [release()], "withdrawn_release_ids": [], "revoked_key_ids": []}


class ReleaseFeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Fixed, public synthetic seeds only; no generated or persisted keys.
        cls.private = {name: Ed25519PrivateKey.from_private_bytes(bytes([value]) * 32)
                       for name, value in (("example-old", 1), ("example-new", 2), ("example-other", 3))}
        cls.keys = {name: base64.b64encode(key.public_key().public_bytes_raw()).decode("ascii")
                    for name, key in cls.private.items()}

    def sidecar(self, raw, signers=("example-old",)):
        return feed.canonical_bytes({"signatures": [
            {"key_id": name, "signature": base64.b64encode(self.private[name].sign(raw)).decode("ascii")}
            for name in signers]})

    def verified(self, value=_MISSING, **kwargs):
        value = index() if value is _MISSING else value
        raw = feed.canonical_bytes(value)
        signers = kwargs.pop("signers", ("example-old",))
        return feed.verify_index(raw, self.sidecar(raw, signers), keys=kwargs.pop("keys", self.keys),
                                 repository=REPOSITORY, now=kwargs.pop("now", NOW), **kwargs)

    def rejected(self, value, code="invalid_index", **kwargs):
        with self.assertRaises(feed.FeedError) as caught:
            self.verified(value, **kwargs)
        self.assertIsInstance(caught.exception, ValueError)
        self.assertEqual(caught.exception.code, code)
        self.assertTrue(str(caught.exception))

    def selected(self, value=_MISSING, **kwargs):
        return feed.select_release(self.verified(value), installed=kwargs.pop("installed", INSTALLED),
                                   kind=kwargs.pop("kind", "skill"), system=kwargs.pop("system", "darwin"),
                                   arch=kwargs.pop("arch", "arm64"),
                                   trusted_keys=kwargs.pop("trusted_keys", self.keys), **kwargs)

    def assert_unavailable(self, result, code):
        self.assertEqual(set(result), {"available", "reason_code", "message"})
        self.assertIsNone(result["available"])
        self.assertEqual(result["reason_code"], code)
        self.assertTrue(result["message"])

    def test_canonical_bytes_matches_signed_zip_utf8_json(self):
        self.assertEqual(feed.canonical_bytes({"z": "한글", "a": [1, True, None]}),
                         b'{"a":[1,true,null],"z":"\xed\x95\x9c\xea\xb8\x80"}')
        for bad in (float("nan"), float("inf"), {1: "ambiguous"}, "\ud800", {"bad": set()}):
            with self.subTest(value=repr(bad)), self.assertRaises(feed.FeedError):
                feed.canonical_bytes(bad)

    def test_original_schema_is_returned_without_hash_or_trust_fields(self):
        value = index()
        self.assertEqual(self.verified(value), value)
        self.assertEqual(set(self.verified(value)), set(value))

    def test_core_import_and_selection_work_without_optional_cryptography(self):
        # A new interpreter ensures no cached crypto modules conceal eager imports.
        script = '''
import builtins
import json
import sys
original_import = builtins.__import__
def without_crypto(name, *args, **kwargs):
    if name == "cryptography" or name.startswith("cryptography."):
        raise ImportError("synthetic missing optional dependency")
    return original_import(name, *args, **kwargs)
builtins.__import__ = without_crypto
import release_feed
value = json.loads(sys.argv[1])
assert release_feed.canonical_bytes(value)
result = release_feed.select_release(value, installed=json.loads(sys.argv[3]),
    kind="skill", system="darwin", arch="arm64", trusted_keys={"example-old"})
assert result["reason_code"] == "available", result
try:
    release_feed.verify_index(sys.argv[1], sys.argv[2], keys={}, repository="example/career-room")
except release_feed.FeedError as exc:
    assert exc.code == "dependency_missing", exc.code
    assert "cryptography" in str(exc)
else:
    raise AssertionError("missing dependency was not reported")
assert not any(name == "cryptography" or name.startswith("cryptography.") for name in sys.modules)
'''
        raw = feed.canonical_bytes(index())
        result = subprocess.run([sys.executable, "-B", "-c", script, raw.decode("utf-8"),
                                 self.sidecar(raw).decode("utf-8"), json.dumps(INSTALLED)],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_entire_original_utf8_is_signed_not_reserialized(self):
        value = index()
        raw = json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
        signature = self.sidecar(raw)
        self.assertEqual(feed.verify_index(raw, signature, keys=self.keys, repository=REPOSITORY, now=NOW), value)
        for changed in (raw + b"\n", raw.replace(b"  ", b" ", 1), feed.canonical_bytes(value)):
            with self.subTest(length=len(changed)), self.assertRaises(feed.FeedError) as caught:
                feed.verify_index(changed, signature, keys=self.keys, repository=REPOSITORY, now=NOW)
            self.assertEqual(caught.exception.code, "signature_invalid")

    def test_unknown_wrong_and_empty_trust_fail(self):
        value = index()
        for keys in ({}, {"example-new": self.keys["example-new"]},
                     {"example-old": self.keys["example-other"]}):
            with self.subTest(keys=list(keys)):
                self.rejected(value, "signature_invalid", keys=keys)

    def test_old_new_dual_signatures_allow_either_trust_generation(self):
        for trusted in ("example-old", "example-new"):
            with self.subTest(trusted=trusted):
                self.assertEqual(self.verified(signers=("example-old", "example-new"),
                                               keys={trusted: self.keys[trusted]}), index())

    def test_valid_trusted_signature_survives_unverifiable_extra_signature(self):
        raw = feed.canonical_bytes(index())
        sidecar = json.loads(self.sidecar(raw, ("example-old", "example-new")))
        sidecar["signatures"][1]["signature"] = base64.b64encode(bytes(64)).decode("ascii")
        self.assertEqual(feed.verify_index(raw, feed.canonical_bytes(sidecar), keys=self.keys,
                                          repository=REPOSITORY, now=NOW), index())

    def test_duplicate_signer_or_signature_is_rejected(self):
        raw = feed.canonical_bytes(index())
        signed = json.loads(self.sidecar(raw))
        for entry in (deepcopy(signed["signatures"][0]),
                      dict(signed["signatures"][0], key_id="example-new")):
            sidecar = {"signatures": signed["signatures"] + [entry]}
            with self.subTest(key=entry["key_id"]), self.assertRaises(feed.FeedError) as caught:
                feed.verify_index(raw, feed.canonical_bytes(sidecar), keys=self.keys, repository=REPOSITORY, now=NOW)
            self.assertEqual(caught.exception.code, "invalid_index")

    def test_signature_encoding_is_strict_even_for_unknown_signers(self):
        raw = feed.canonical_bytes(index())
        for bad in (None, "!!!!", "AA==", base64.b64encode(bytes(65)).decode("ascii"),
                    base64.b64encode(bytes(64)).decode("ascii") + "\n"):
            sidecar = json.loads(self.sidecar(raw))
            sidecar["signatures"].append({"key_id": "example-unknown", "signature": bad})
            with self.subTest(signature=bad), self.assertRaises(feed.FeedError) as caught:
                feed.verify_index(raw, feed.canonical_bytes(sidecar), keys=self.keys, repository=REPOSITORY, now=NOW)
            self.assertEqual(caught.exception.code, "signature_invalid")

    def test_empty_or_malformed_sidecars_fail(self):
        raw = feed.canonical_bytes(index())
        for sidecar in ({"signatures": []}, {"key_id": "example-old", "signature": "AA=="},
                        {"signatures": {}, "extra": 1}, {"signatures": [None]}):
            with self.subTest(sidecar=sidecar), self.assertRaises(feed.FeedError):
                feed.verify_index(raw, feed.canonical_bytes(sidecar), keys=self.keys, repository=REPOSITORY, now=NOW)

    def test_revoked_index_signer_cannot_authorize_its_own_feed(self):
        value = index()
        value["revoked_key_ids"] = ["example-old"]
        self.rejected(value, "revoked", keys={"example-old": self.keys["example-old"]})
        self.assertEqual(self.verified(value, signers=("example-old", "example-new")), value)

    def test_previously_revoked_key_cannot_authorize_its_own_reinstatement(self):
        previous = dict(index(), index_sequence=6, revoked_key_ids=["example-old"])
        self.rejected(index(), "revoked", previous=previous)
        self.rejected(index(), "revoked", previous=previous, signers=("example-new",))
        value = index()
        value["revoked_key_ids"] = ["example-old"]
        self.assertEqual(self.verified(value, previous=previous, signers=("example-new",)), value)

    def test_duplicate_json_fields_at_every_level_are_rejected(self):
        original = feed.canonical_bytes(index())
        raws = [original.replace(b'"index_sequence":7', b'"index_sequence":7,"index_sequence":8'),
                original.replace(b'"sequence":12003', b'"sequence":12003,"sequence":12004'),
                original.replace(b'"size":1234', b'"size":1234,"size":4321', 1)]
        for raw in raws:
            with self.subTest(raw_length=len(raw)), self.assertRaises(feed.FeedError) as caught:
                feed.verify_index(raw, self.sidecar(raw), keys=self.keys, repository=REPOSITORY, now=NOW)
            self.assertEqual(caught.exception.code, "invalid_index")
        sidecar = self.sidecar(original).replace(b'"key_id":"example-old"',
                                               b'"key_id":"example-old","key_id":"example-new"')
        with self.assertRaises(feed.FeedError):
            feed.verify_index(original, sidecar, keys=self.keys, repository=REPOSITORY, now=NOW)

    def test_utf8_only_no_bom_nonfinite_surrogates_or_trailing_json(self):
        original = feed.canonical_bytes(index())
        raws = [original.decode().encode("utf-16"), b"\xef\xbb\xbf" + original,
                original + b"{}", b"\xff", original.replace(b'"size":1234', b'"size":NaN', 1),
                original.replace(b'"size":1234', b'"size":1e999', 1),
                original.replace(b'"summary":', b'"surrogate":"\\ud800","summary":', 1)]
        for raw in raws:
            with self.subTest(prefix=raw[:12]), self.assertRaises(feed.FeedError) as caught:
                feed.verify_index(raw, self.sidecar(raw), keys=self.keys, repository=REPOSITORY, now=NOW)
            self.assertEqual(caught.exception.code, "invalid_index")

    def test_input_size_limits(self):
        raw = feed.canonical_bytes(index())
        for data, sidecar in ((b" " * (feed.MAX_INDEX_BYTES + 1), self.sidecar(raw)),
                              (raw, b" " * (feed.MAX_SIGNATURE_BYTES + 1))):
            with self.subTest(sizes=(len(data), len(sidecar))), self.assertRaises(feed.FeedError):
                feed.verify_index(data, sidecar, keys=self.keys, repository=REPOSITORY, now=NOW)

    def test_missing_extra_and_wrong_root_fields_are_rejected(self):
        for field in index():
            value = index()
            del value[field]
            with self.subTest(missing=field):
                self.rejected(value)
        value = index()
        value["_sha256"] = "0" * 64
        self.rejected(value)
        for value in (None, [], "not-an-index"):
            self.rejected(value)
        for field, wrong in (("format", "other/1"), ("channel", "beta"), ("releases", {})):
            value = index()
            value[field] = wrong
            self.rejected(value)

    def test_boolean_float_zero_and_negative_numeric_fields_are_rejected(self):
        for field in ("index_sequence", "sequence", "size", "min_updater", "data_schema",
                      "read_schema_min", "read_schema_max", "contract_version"):
            for wrong in (True, 1.0, 0, -1, "1", None):
                value = index()
                target = (value if field == "index_sequence" else value["releases"][0]
                          if field == "sequence" else value["releases"][0]["artifacts"][0])
                target[field] = wrong
                with self.subTest(field=field, wrong=wrong):
                    self.rejected(value)

    def test_invalid_versions_ids_hashes_sizes_and_schema_ranges(self):
        for version in ("v0.12.3", "0.12", "01.12.3", "0.12.03", "0.12.3-rc.1", "0.12.3+build", "../1.2.3"):
            value = index()
            value["releases"][0]["version"] = version
            self.rejected(value)
        for field, wrong in (("signing_key_id", "../key"), ("sha256", "0" * 63),
                             ("sha256", "A" * 64), ("size", feed.MAX_PACKAGE_BYTES + 1),
                             ("read_schema_min", 2), ("read_schema_max", 0)):
            value = index()
            value["releases"][0]["artifacts"][0][field] = wrong
            with self.subTest(field=field, wrong=wrong):
                self.rejected(value)
        value = index()
        value["releases"][0]["release_id"] = ".."
        self.rejected(value)

    def test_unauthorized_repository_and_noncanonical_artifact_paths(self):
        value = index()
        value["repository"] = "other/repository"
        self.rejected(value, "repository_mismatch")
        canonical = index()["releases"][0]["artifacts"][0]["url"]
        bad_urls = [canonical.replace("https:", "http:"), canonical.replace("github.com", "github.com.evil.test"),
                    canonical.replace("github.com", "user" + "@" + "github.com"), canonical.replace("github.com", "github.com:443"),
                    canonical.replace(REPOSITORY, "other/repository"), canonical.replace("v0.12.3", "v0.12.4"),
                    canonical.replace("v0.12.3", "%760.12.3"), canonical.replace("/download/", "/download/../"),
                    canonical + "?download=1", canonical + "#fragment", canonical.replace("/releases/", "\\releases/"),
                    canonical.replace("update.zip", "setup.zip"), canonical.replace("https://", "//")]
        for url in bad_urls:
            value = index()
            value["releases"][0]["artifacts"][0]["url"] = url
            with self.subTest(url=url):
                self.rejected(value, "repository_mismatch")

    def test_mixed_os_arch_kind_and_non_update_files_are_rejected(self):
        for kind, system, arch in (("app", "linux", "arm64"), ("app", "any", "any"),
                                   ("skill", "darwin", "arm64"), ("app", "darwin", "any"),
                                   ("app", "win32", "amd64"), ("installer", "any", "any")):
            value = index()
            target = value["releases"][0]["artifacts"][0]
            target.update(kind=kind, platform=system, arch=arch)
            with self.subTest(target=(kind, system, arch)):
                self.rejected(value)
        for field, wrong in (("name", "CareerRoom.zip"), ("platform", "win32")):
            value = index()
            value["releases"][0]["artifacts"][1][field] = wrong
            self.rejected(value, "repository_mismatch")

    def test_duplicate_release_versions_ids_sequences_and_targets_are_rejected(self):
        for changed in ({}, {"release_id": "example-other"}, {"sequence": 12004, "release_id": "example-other"}):
            value = index()
            value["releases"].append(dict(deepcopy(value["releases"][0]), **changed))
            self.rejected(value)
        for field, wrong in (("release_id", "example-12003"), ("sequence", 12003)):
            value = index()
            newer = release("0.12.4", 12004)
            newer[field] = wrong
            value["releases"].append(newer)
            self.rejected(value)
        for changed in ({}, {"signing_key_id": "example-new"}, {"sha256": "0" * 64}):
            value = index()
            value["releases"][0]["artifacts"].append(dict(value["releases"][0]["artifacts"][0], **changed))
            self.rejected(value)

    def test_empty_release_list_is_valid_but_empty_artifacts_are_not(self):
        value = index()
        value["releases"] = []
        self.assertEqual(self.verified(value), value)
        self.assert_unavailable(self.selected(value), "up_to_date")
        value = index()
        value["releases"][0]["artifacts"] = []
        self.rejected(value)

    def test_withdrawal_and_revocation_lists_have_unique_valid_ids(self):
        for field in ("withdrawn_release_ids", "revoked_key_ids"):
            for wrong in (None, {}, ["example", "example"], ["../example"], [True]):
                value = index()
                value[field] = wrong
                self.rejected(value)
            value = index()
            value[field] = ["example-not-listed-any-more"]
            self.assertEqual(self.verified(value), value)

    def test_utc_time_order_and_timezone_are_strict(self):
        for wrong in ("2026-10-17", "2026-10-17T12:00:00", "2026-10-17T12:00:00+09:00",
                      "2026-10-17 12:00:00Z", "2026-02-30T12:00:00Z", "tomorrow", True):
            for field in ("published_at", "expires_at"):
                value = index()
                value[field] = wrong
                self.rejected(value)
        value = index()
        value["expires_at"] = value["published_at"]
        self.rejected(value)
        self.rejected(index(), now=NOW.replace(tzinfo=None))
        self.assertEqual(self.verified(now=NOW.astimezone(timezone(timedelta(hours=9)))), index())

    def test_clock_skew_future_and_expiration_limits(self):
        for offset, code in ((timedelta(minutes=4), None), (timedelta(minutes=5), None),
                             (timedelta(minutes=6), "invalid_index")):
            value = index()
            value["published_at"] = timestamp(NOW + offset)
            if code:
                self.rejected(value, code)
            else:
                self.assertEqual(self.verified(value), value)
        for offset, code in ((timedelta(minutes=4), None), (timedelta(minutes=5), "expired"),
                             (timedelta(minutes=6), "expired")):
            value = index()
            value["expires_at"] = timestamp(NOW - offset)
            if code:
                self.rejected(value, code)
            else:
                self.assertEqual(self.verified(value), value)

    def test_index_sequence_is_independent_of_application_sequence(self):
        value = index()
        value["index_sequence"] = 1
        self.assertEqual(self.selected(value)["available"]["index_sequence"], 1)
        value["index_sequence"] = 2
        value["withdrawn_release_ids"] = ["example-old-release"]
        self.assertEqual(self.verified(value, previous={"index_sequence": 1}), value)

    def test_rollback_and_same_sequence_equivocation_use_original_hash(self):
        raw = feed.canonical_bytes(index())
        previous = dict(self.verified(), _sha256=hashlib.sha256(raw).hexdigest())
        self.assertEqual(self.verified(previous=previous), index())
        self.rejected(index(), "rollback", previous={"index_sequence": 8})
        changed = index()
        changed["releases"][0]["summary"] = "다른 합성 안내"
        self.rejected(changed, "rollback", previous=previous)
        changed["index_sequence"] += 1
        self.assertEqual(self.verified(changed, previous=previous), changed)
        noncanonical = json.dumps(index(), indent=2).encode()
        with self.assertRaises(feed.FeedError) as caught:
            feed.verify_index(noncanonical, self.sidecar(noncanonical), keys=self.keys,
                              repository=REPOSITORY, now=NOW, previous=previous)
        self.assertEqual(caught.exception.code, "rollback")

    def test_minimal_and_legacy_previous_checkpoints(self):
        self.assertEqual(self.verified(previous={"index_sequence": 7}), index())
        digest = hashlib.sha256(feed.canonical_bytes(index())).hexdigest()
        self.assertEqual(self.verified(previous={"index_sequence": 7, "sha256": digest}), index())
        for previous in ({"index_sequence": True}, {"index_sequence": 7, "_sha256": "bad"},
                         {"index_sequence": 7, "_sha256": "0" * 64, "sha256": "1" * 64}):
            self.rejected(index(), previous=previous)
        self.rejected(index(), "repository_mismatch", previous={"index_sequence": 7, "repository": "other/repo"})

    def test_publication_time_cannot_go_back_on_higher_index_sequence(self):
        previous = dict(index(), index_sequence=6)
        previous["published_at"] = timestamp(NOW - timedelta(minutes=30))
        self.rejected(index(), "rollback", previous=previous)
        # An expired checkpoint must not prevent receiving a fresh index.
        previous["published_at"] = timestamp(NOW - timedelta(days=2))
        previous["expires_at"] = timestamp(NOW - timedelta(days=1))
        self.assertEqual(self.verified(previous=previous), index())

    def test_resigning_or_withdrawing_with_new_index_sequence_keeps_app_version(self):
        value = index()
        previous = dict(value, _sha256=hashlib.sha256(feed.canonical_bytes(value)).hexdigest())
        value["index_sequence"] += 1
        value["revoked_key_ids"] = ["example-old"]
        self.assertEqual(self.verified(value, previous=previous, signers=("example-new",)), value)
        value["withdrawn_release_ids"] = ["example-12003"]
        self.assertEqual(self.verified(value, previous=previous, signers=("example-new",)), value)

    def test_available_flattened_artifact_contains_identity_and_package_key(self):
        value = index()
        before = deepcopy(value)
        installed = deepcopy(INSTALLED)
        result = self.selected(value, installed=installed)
        expected = dict(value["releases"][0]["artifacts"][0], version="0.12.3", sequence=12003,
                        release_id="example-12003", summary="합성 업데이트 안내", index_sequence=7)
        self.assertEqual(result["reason_code"], "available")
        self.assertEqual(result["available"], expected)
        self.assertEqual(result["available"]["signing_key_id"], "example-old")
        self.assertEqual(value, before)
        self.assertEqual(installed, INSTALLED)
        result["available"]["name"] = "caller-change"
        self.assertEqual(value, before)

    def test_each_canonical_platform_arch_selects_exact_target(self):
        for system in ("darwin", "win32"):
            for arch in ("arm64", "x86_64"):
                result = self.selected(kind="app", system=system, arch=arch)
                self.assertEqual(result["reason_code"], "available")
                self.assertEqual((result["available"]["platform"], result["available"]["arch"]), (system, arch))
                self.assertEqual(self.selected(system=system, arch=arch)["available"]["kind"], "skill")

    def test_unsupported_runtime_and_missing_target_do_not_offer_wrong_package(self):
        for system, arch in (("linux", "arm64"), ("darwin", "amd64"), ("win32", "any")):
            self.assert_unavailable(self.selected(system=system, arch=arch), "unsupported_platform")
        value = index()
        value["releases"] = [release(targets=[("app", "win32", "x86_64")])]
        self.assert_unavailable(self.selected(value), "unsupported_platform")
        self.assert_unavailable(self.selected(value, kind="app"), "unsupported_platform")

    def test_semantic_version_order_and_all_releases_are_considered(self):
        value = index()
        value["releases"] = [release("0.9.9", 9999), release("0.12.4", 12004),
                             release("0.12.3", 12003), release("0.12.10", 12010)]
        self.assertEqual(self.selected(value)["available"]["version"], "0.12.10")
        value["releases"][3]["artifacts"] = [artifact("0.12.10", kind="app", system="win32", arch="arm64")]
        self.assertEqual(self.selected(value)["available"]["version"], "0.12.4")

    def test_newest_compatible_known_key_bridge_precedes_unknown_key_latest(self):
        value = index()
        value["releases"] = [release("0.12.5", 12005, key="example-new"),
                             release("0.12.3", 12003), release("0.12.4", 12004)]
        result = self.selected(value, trusted_keys={"example-old": self.keys["example-old"]})
        self.assertEqual(result["reason_code"], "available")
        self.assertEqual(result["available"]["version"], "0.12.4")
        self.assertEqual(result["available"]["signing_key_id"], "example-old")
        self.assertIn("전환", result["message"])
        self.assertEqual(self.selected(value)["available"]["version"], "0.12.5")

    def test_bridge_must_be_newer_compatible_and_not_withdrawn_or_revoked(self):
        value = index()
        value["releases"] = [release("0.12.5", 12005, key="example-new"),
                             release("0.12.4", 12004), release("0.12.3", 12003),
                             release("0.12.1", 12001)]
        value["releases"][1]["artifacts"][0]["min_updater"] = 2
        value["withdrawn_release_ids"] = ["example-12003"]
        self.assert_unavailable(self.selected(value, trusted_keys={"example-old"}), "key_transition_required")
        value["withdrawn_release_ids"] = []
        self.assertEqual(self.selected(value, trusted_keys={"example-old"})["available"]["version"], "0.12.3")

    def test_unknown_package_signer_cannot_inherit_feed_signer_trust(self):
        value = index()
        value["releases"] = [release(key="example-new")]
        self.assert_unavailable(self.selected(value, trusted_keys={"example-old"}), "key_transition_required")
        self.assert_unavailable(self.selected(value, trusted_keys={}), "key_transition_required")

    def test_withdrawn_release_and_revoked_package_key_are_blocked(self):
        value = index()
        value["withdrawn_release_ids"] = ["example-12003"]
        self.assert_unavailable(self.selected(value), "withdrawn")
        value = index()
        value["revoked_key_ids"] = ["example-old"]
        verified = self.verified(value, signers=("example-new",))
        result = feed.select_release(verified, installed=INSTALLED, kind="skill", system="darwin",
                                     arch="arm64", trusted_keys=self.keys)
        self.assert_unavailable(result, "withdrawn")
        value["releases"].append(release("0.12.4", 12004, key="example-new"))
        verified = self.verified(value, signers=("example-new",))
        self.assertEqual(feed.select_release(verified, installed=INSTALLED, kind="skill", system="darwin",
                                            arch="arm64", trusted_keys=self.keys)["available"]["version"], "0.12.4")

    def test_installed_withdrawal_is_reported_when_no_new_release_exists(self):
        value = index()
        value["releases"] = []
        value["withdrawn_release_ids"] = [INSTALLED["release_id"]]
        self.assert_unavailable(self.selected(value), "withdrawn")

    def test_updater_contract_data_schema_and_sequence_compatibility(self):
        for changes in ({"min_updater": 2}, {"contract_version": 2},
                        {"data_schema": 2, "read_schema_max": 2},
                        {"data_schema": 2, "read_schema_min": 2, "read_schema_max": 2}):
            value = index()
            value["releases"][0]["artifacts"][0].update(changes)
            self.assert_unavailable(self.selected(value), "incompatible")
        value = index()
        value["releases"][0]["sequence"] = INSTALLED["sequence"]
        self.assert_unavailable(self.selected(value), "incompatible")
        value["releases"][0]["sequence"] -= 1
        self.assert_unavailable(self.selected(value), "incompatible")

    def test_incompatible_latest_falls_back_to_latest_compatible_release(self):
        value = index()
        value["releases"].append(release("0.12.4", 12004))
        value["releases"][1]["artifacts"][0]["min_updater"] = 2
        self.assertEqual(self.selected(value)["available"]["version"], "0.12.3")
        capable = dict(INSTALLED, updater_version=2)
        self.assertEqual(self.selected(value, installed=capable)["available"]["version"], "0.12.4")

    def test_equal_and_lower_versions_never_become_candidates_even_with_higher_sequence(self):
        value = index()
        value["releases"] = [release("0.12.2", 12003), release("0.12.1", 12004)]
        self.assert_unavailable(self.selected(value), "up_to_date")
        value["index_sequence"] = 12005
        self.assert_unavailable(self.selected(value), "up_to_date")

    def test_malformed_installed_or_trust_metadata_fails_closed(self):
        for changed in ({"version": "garbage"}, {"sequence": True}, {"data_schema": None},
                        {"updater_version": 0}, {"contract_version": 1.0},
                        {"release_id": []}, {"signing_key_id": {}}):
            with self.subTest(changed=changed), self.assertRaises(feed.FeedError):
                self.selected(installed=dict(INSTALLED, **changed))
        for keys in ("example-old", None, ["../key"]):
            with self.subTest(keys=keys), self.assertRaises(feed.FeedError):
                self.selected(trusted_keys=keys)

    def test_installed_kind_cannot_be_silently_swapped(self):
        self.assert_unavailable(self.selected(installed=dict(INSTALLED, kind="app")), "incompatible")


if __name__ == "__main__":
    unittest.main()
