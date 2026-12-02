"""Errata and completion-certificate tracking for screening subtitles.

This module answers one question for a rectification case:

    Which exhibition hall actually put the corrected sentence on screen, and
    when?

It deliberately keeps several facts apart that are easy to conflate:

* the original and the revised submission, each with per-anchor text and
  hand-over / acceptance times;
* the errata notice (what was wrong, on which anchors, what replaces it);
* receipt of the *notice* versus receipt of the *replacement segment*;
* an authentic on-screen sample, tied to one specific screening identity.

A hall is certified only when an authentic sample taken after the replacement
segment truly arrived (and before sampling ended) shows the new sentence.  A
same-named subtitle from another screening, a segment that never went on
screen, or a screenshot forwarded from another hall never counts.

The public store contains no private correction drafts, no responsible-person
names and no screenshot image references; those live in a 0700/0600 private
store so that the published case receipt cannot leak them.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ERRATA_SCHEMA = "collab-errata-case/v1"
ERRATA_PRIVATE_SCHEMA = "collab-errata-private/v1"
CERTIFICATE_SCHEMA = "collab-completion-certificate/v1"
BATCH_SCHEMA = "collab-closeout-batch/v1"
RECEIPT_SCHEMA = "collab-case-receipt/v1"

# Per-anchor evaluation statuses.
QUALIFIED = "qualified"
NO_CLAIM = "no_claim"
NO_NOTICE = "no_notice"
NOTICE_ONLY = "notice_received_only"
SEGMENT_OTHER_SCREENING = "segment_other_screening"
SEGMENT_NOT_COMPLIANT = "segment_not_compliant"
SEGMENT_UNBACKED = "segment_unbacked"
SEGMENT_NO_SCREEN = "segment_received_no_screen"
PAST_DEADLINE = "past_deadline"
SAMPLED_BEFORE_ARRIVAL = "sampled_before_arrival"
SAMPLED_AFTER_END = "sampled_after_sampling_end"
ARRIVAL_AFTER_SAMPLING = "segment_arrived_after_sampling"
OLD_STILL = "old_sentence_still_present"
SCREENSHOT_OTHER_SCREENING = "screenshot_other_screening"
SCREENSHOT_TEXT_MISMATCH = "screenshot_text_mismatch"
SCREENSHOT_UNAUTHENTIC = "screenshot_not_authentic"
SCREENSHOT_FORWARDED = "screenshot_forwarded"
SCREENSHOT_SHARED = "screenshot_shared"
SCREENSHOT_MISSING = "screenshot_missing"
HELD = "held_for_review"

# Human-facing labels for the public board.  Note "已修" is reachable only
# from SEGMENT_RECEIVED + a qualifying on-screen sample, never from a notice.
STATUS_LABELS = {
    QUALIFIED: "已修",
    NO_CLAIM: "未声称改句",
    NO_NOTICE: "未收通知",
    NOTICE_ONLY: "已收通知未收替段",
    SEGMENT_OTHER_SCREENING: "替段属另一场",
    SEGMENT_NOT_COMPLIANT: "替段未含新句",
    SEGMENT_UNBACKED: "替段无签收来件",
    SEGMENT_NO_SCREEN: "已收替段待上屏",
    PAST_DEADLINE: "逾补正期限",
    SAMPLED_BEFORE_ARRIVAL: "截屏早于替段到站",
    SAMPLED_AFTER_END: "截屏晚于采样结束",
    ARRIVAL_AFTER_SAMPLING: "替段到站晚于采样结束",
    OLD_STILL: "旧句仍在",
    SCREENSHOT_OTHER_SCREENING: "截屏属另一场",
    SCREENSHOT_TEXT_MISMATCH: "截屏未见新句",
    SCREENSHOT_UNAUTHENTIC: "截屏未经确认",
    SCREENSHOT_FORWARDED: "截屏系转达",
    SCREENSHOT_SHARED: "截屏重复待核",
    SCREENSHOT_MISSING: "尚无截屏",
    HELD: "暂存待核",
}

PENDING_STATUSES = {SCREENSHOT_SHARED, HELD}


class ErrataError(Exception):
    """Base error for the errata case model."""


class NotCertifiable(ErrataError):
    """Raised when a hall does not yet have complete, compliant evidence."""

    def __init__(self, evaluation: Dict[str, Any]):
        self.evaluation = evaluation
        reason = evaluation.get("status", "not_certifiable")
        super().__init__(f"hall {evaluation.get('hall_id')} is not certifiable: {reason}")


class ScreenshotShared(NotCertifiable):
    """Raised when a certificate would reuse another hall's screenshot."""

    def __init__(self, evaluation: Dict[str, Any], shared_with: Sequence[str]):
        super().__init__(evaluation)
        self.shared_with = list(shared_with)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dt(value: Optional[str]) -> Optional[datetime]:
    if value is None:
        return None
    text = value.replace("Z", "+00:00")
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def body_hash(body: Dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


def atomic_write_text(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise


def write_json(path: Path, value: Any, mode: int = 0o644) -> None:
    atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n", mode)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


class ErrataCase:
    """A file-backed errata case with immutable completion certificates."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.case_path = self.root / "case.json"
        if not self.case_path.exists():
            raise FileNotFoundError(f"not an errata case: {self.root}")
        self.case = read_json(self.case_path)
        self.ledger_path = self.root / "certificate_ledger.json"
        self.ledger = read_json(self.ledger_path) if self.ledger_path.exists() else {}
        self.private_path = self.root / "private" / "private.json"
        self.private: Optional[Dict[str, Any]] = None
        if self.private_path.exists():
            self.private = read_json(self.private_path)
        self.cert_dir = self.root / "certificates"
        self.closeout_dir = self.root / "closeouts"
        self.receipt_dir = self.root / "receipts"

    # ---------- setup and persistence ----------

    @classmethod
    def create(
        cls,
        root: str | Path,
        *,
        case_id: str,
        source_hall: str,
        anchors: Sequence[Tuple[str, str, str]],
    ) -> "ErrataCase":
        """Create a case.

        ``anchors`` is a sequence of ``(anchor_id, old_text, new_text)``.  The
        errata notice covers exactly these anchors; nothing else is touched.
        """
        root = Path(root)
        if (root / "case.json").exists():
            raise FileExistsError(f"errata case already exists: {root}")
        if not anchors:
            raise ValueError("at least one errata anchor is required")
        ids = [a[0] for a in anchors]
        if len(ids) != len(set(ids)):
            raise ValueError("anchor ids must be unique")

        case = {
            "schema": ERRATA_SCHEMA,
            "case_id": case_id,
            "source_hall": source_hall,
            "created_at": utc_now(),
            "status": "open",
            "anchors": [
                {"id": anchor_id, "old_text": old, "new_text": new}
                for anchor_id, old, new in anchors
            ],
            "public_halls": {},
            "halls": {},
            "rounds": {},
            "round_order": [],
            "current_round": None,
            "round_seq": 0,
            "sample_seq": 0,
            "certificate_seq": 0,
            "batch_seq": 0,
            "certificates": {},
            "history": [],
            "policy": {
                "certification_mode": "individual-or-batch",
                "public_fixed_label_source": "segment-arrival-plus-authentic-sample",
                "notice_alone_shows_fixed": False,
                "screenshot_must_be_onsite_and_authentic": True,
                "duplicate_screenshot_across_halls": "suspend-and-flag",
            },
        }
        private = {
            "schema": ERRATA_PRIVATE_SCHEMA,
            "drafts": {},
            "responsible_persons": {},
            "sample_images": {},
            "journal": [],
        }

        root.mkdir(parents=True, exist_ok=True)
        for dirname in ("certificates", "closeouts", "receipts", "exchange"):
            (root / dirname).mkdir(exist_ok=True)
        private_dir = root / "private"
        private_dir.mkdir(mode=0o700, exist_ok=True)
        os.chmod(private_dir, 0o700)

        write_json(root / "case.json", case)
        write_json(root / "certificate_ledger.json", {})
        write_json(private_dir / "private.json", private, mode=0o600)
        os.chmod(private_dir / "private.json", 0o600)
        return cls(root)

    def save(self) -> None:
        write_json(self.case_path, self.case)
        write_json(self.ledger_path, self.ledger)

    def save_private(self) -> None:
        if self.private is None:
            raise PermissionError("errata case has no private store")
        write_json(self.private_path, self.private, mode=0o600)
        os.chmod(self.private_path, 0o600)

    def _record(self, action: str, **fields: Any) -> None:
        entry = {"at": utc_now(), "action": action}
        entry.update(fields)
        self.case["history"].append(entry)

    # ---------- halls, rounds and anchors ----------

    def add_hall(
        self,
        hall_id: str,
        public_name: str,
        *,
        claimed_new_sentence: bool = True,
    ) -> Dict[str, Any]:
        if not public_name:
            raise ValueError("a public display name is required")
        hall = self.case["halls"].get(hall_id)
        if hall is None:
            hall = {
                "hall_id": hall_id,
                "public_name": public_name,
                "claimed_new_sentence": bool(claimed_new_sentence),
                "submissions": [],
                "notice_receipts": [],
                "segment_receipts": [],
                "samples": [],
                "hold": None,
            }
            self.case["halls"][hall_id] = hall
        else:
            hall["public_name"] = public_name
            hall["claimed_new_sentence"] = bool(claimed_new_sentence)
        # Only approved names may ever be printed on a public certificate.
        self.case["public_halls"][hall_id] = public_name
        self._record("add_hall", hall_id=hall_id, public_name=public_name)
        self.save()
        return hall

    def set_claim(self, hall_id: str, claimed: bool) -> None:
        hall = self._hall(hall_id)
        hall["claimed_new_sentence"] = bool(claimed)
        self._record("set_claim", hall_id=hall_id, claimed=bool(claimed))
        self.save()

    def hold_for_review(self, hall_id: str, reason: str) -> None:
        """Temporarily shelve a hall whose case is genuinely ambiguous.

        A held hall is listed as pending and cannot be certified or appear in a
        batch closeout.  Releasing the hold restores normal evaluation.
        """
        hall = self._hall(hall_id)
        hall["hold"] = {"reason": reason, "at": utc_now()}
        self._record("hold_for_review", hall_id=hall_id)
        self.save()

    def release_hold(self, hall_id: str) -> None:
        hall = self._hall(hall_id)
        hall["hold"] = None
        self._record("release_hold", hall_id=hall_id)
        self.save()

    def add_round(
        self,
        screening_identity: str,
        *,
        deadline: Optional[str] = None,
        sampling_end: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not screening_identity:
            raise ValueError("a screening identity is required")
        self.case["round_seq"] += 1
        round_id = f"R{self.case['round_seq']}"
        round_obj = {
            "round_id": round_id,
            "screening_identity": screening_identity,
            "deadline": deadline,
            "sampling_end": sampling_end,
            "created_at": utc_now(),
            "closed_at": None,
            "status": "open",
        }
        self.case["rounds"][round_id] = round_obj
        self.case["round_order"].append(round_id)
        self.case["current_round"] = round_id
        self._record(
            "add_round",
            round_id=round_id,
            screening_identity=screening_identity,
            deadline=deadline,
        )
        self.save()
        return round_obj

    def _hall(self, hall_id: str) -> Dict[str, Any]:
        hall = self.case["halls"].get(hall_id)
        if hall is None:
            raise KeyError(f"unknown hall: {hall_id}")
        return hall

    def _anchor_spec(self, anchor_id: str) -> Dict[str, Any]:
        for anchor in self.case["anchors"]:
            if anchor["id"] == anchor_id:
                return anchor
        raise KeyError(f"anchor not covered by the errata notice: {anchor_id}")

    def _round(self, round_id: Optional[str] = None) -> Dict[str, Any]:
        rid = round_id or self.case.get("current_round")
        if not rid or rid not in self.case["rounds"]:
            raise KeyError(f"unknown round: {round_id}")
        return self.case["rounds"][rid]

    # ---------- submissions, notice and replacement-segment receipts ----------

    def record_submission(
        self,
        hall_id: str,
        round_id: Optional[str],
        *,
        kind: str,
        segments: Dict[str, str],
        handed_at: str,
        accepted_at: Optional[str],
        screening_identity: Optional[str] = None,
        version: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Append an original or revised submission.

        ``segments`` maps anchor ids to the *actual text* in this submission.
        Append-only: earlier submissions are never overwritten, so the first
        submission remains on the record even after later rounds.
        """
        if kind not in {"original", "revised"}:
            raise ValueError("kind must be 'original' or 'revised'")
        hall = self._hall(hall_id)
        round_obj = self._round(round_id)
        for anchor_id in segments:
            self._anchor_spec(anchor_id)
        if version is None:
            version = len(hall["submissions"]) + 1
        submission = {
            "version": int(version),
            "kind": kind,
            "round_id": round_obj["round_id"],
            "screening_identity": screening_identity
            or round_obj["screening_identity"],
            "segments": dict(segments),
            "handed_at": handed_at,
            "accepted_at": accepted_at,
            "recorded_at": utc_now(),
        }
        hall["submissions"].append(submission)
        self._record(
            "submission",
            hall_id=hall_id,
            round_id=round_obj["round_id"],
            version=submission["version"],
            kind=kind,
            handed_at=handed_at,
            accepted_at=accepted_at,
        )
        self.save()
        return submission

    def record_notice_receipt(
        self,
        hall_id: str,
        *,
        received_at: str,
        anchors: Optional[Sequence[str]] = None,
        packet_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Record receipt of the *notice* only; this never marks a fix."""
        hall = self._hall(hall_id)
        covered = list(anchors) if anchors is not None else [
            a["id"] for a in self.case["anchors"]
        ]
        for anchor_id in covered:
            self._anchor_spec(anchor_id)
        receipt = {
            "received_at": received_at,
            "anchors": covered,
            "packet_id": packet_id,
            "recorded_at": utc_now(),
        }
        hall["notice_receipts"].append(receipt)
        self._record(
            "notice_receipt",
            hall_id=hall_id,
            received_at=received_at,
            anchors=covered,
            packet_id=packet_id,
        )
        self.save()
        return receipt

    def record_segment_receipt(
        self,
        hall_id: str,
        round_id: Optional[str],
        anchor_id: str,
        *,
        segment_text: str,
        received_at: str,
        packet_id: Optional[str] = None,
        screening_identity: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Record arrival of a *replacement segment*, separate from the notice.

        ``received_at`` is the arrival time that gates the public "fixed"
        display.  A matching signed revision must also exist for the anchor to
        count; see evaluation.
        """
        hall = self._hall(hall_id)
        round_obj = self._round(round_id)
        self._anchor_spec(anchor_id)
        receipt = {
            "anchor": anchor_id,
            "round_id": round_obj["round_id"],
            "screening_identity": screening_identity
            or round_obj["screening_identity"],
            "segment_text": segment_text,
            "received_at": received_at,
            "packet_id": packet_id,
            "recorded_at": utc_now(),
        }
        hall["segment_receipts"].append(receipt)
        self._record(
            "segment_receipt",
            hall_id=hall_id,
            round_id=round_obj["round_id"],
            anchor=anchor_id,
            received_at=received_at,
            packet_id=packet_id,
        )
        self.save()
        return receipt

    def record_sample(
        self,
        hall_id: str,
        round_id: Optional[str],
        anchor_id: str,
        *,
        observed_text: str,
        sampled_at: str,
        authentic: bool,
        screening_identity: Optional[str] = None,
        source_kind: str = "onsite",
        forwarded_from: Optional[str] = None,
        old_present: bool = False,
        digest: Optional[str] = None,
        sampling_end: Optional[str] = None,
        image_ref: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Record an on-screen sample.

        ``authentic`` is the host's confirmation that the screenshot is real.
        ``image_ref`` is stored only in the private store; the public case keeps
        an opaque digest used to stop one screenshot from impersonating two
        halls.
        """
        hall = self._hall(hall_id)
        round_obj = self._round(round_id)
        self._anchor_spec(anchor_id)
        if source_kind not in {"onsite", "forwarded"}:
            raise ValueError("source_kind must be 'onsite' or 'forwarded'")
        self.case["sample_seq"] += 1
        sample_id = f"SMP-{self.case['sample_seq']:04d}"
        if digest is None:
            # Include the hall in the auto-digest so two halls' genuinely
            # distinct screenshots do not collide.  Reusing a screenshot is
            # expressed by passing an explicit identical digest.
            digest = body_hash(
                {
                    "hall_id": hall_id,
                    "observed_text": observed_text,
                    "sampled_at": sampled_at,
                    "screening_identity": screening_identity
                    or round_obj["screening_identity"],
                }
            )
        sample = {
            "sample_id": sample_id,
            "round_id": round_obj["round_id"],
            "anchor": anchor_id,
            "screening_identity": screening_identity
            or round_obj["screening_identity"],
            "observed_text": observed_text,
            "sampled_at": sampled_at,
            "sampling_end": sampling_end or round_obj.get("sampling_end"),
            "authentic": bool(authentic),
            "source_kind": source_kind,
            "forwarded_from": forwarded_from,
            "old_present": bool(old_present),
            "digest": digest,
            "recorded_at": utc_now(),
        }
        hall["samples"].append(sample)
        if image_ref is not None and self.private is not None:
            self.private["sample_images"][sample_id] = image_ref
            self.save_private()
        self._record(
            "sample",
            hall_id=hall_id,
            round_id=round_obj["round_id"],
            anchor=anchor_id,
            sample_id=sample_id,
            authentic=bool(authentic),
            digest=digest,
        )
        self.save()
        return sample

    # ---------- private metadata (never in a public receipt) ----------

    def _record_private(self, action: str, **fields: Any) -> None:
        if self.private is None:
            return
        self.private.setdefault("journal", []).append(
            {"at": utc_now(), "action": action, **fields}
        )
        self.save_private()

    def set_private_draft(self, hall_id: str, anchor_id: str, text: str) -> None:
        if self.private is None:
            raise PermissionError("errata case has no private store")
        self._hall(hall_id)
        self._anchor_spec(anchor_id)
        self.private["drafts"].setdefault(hall_id, {})[anchor_id] = text
        # Log the action in the private journal, never the draft body and
        # never in the public case history.
        self._record_private("private_draft_updated", hall_id=hall_id, anchor=anchor_id)

    def set_responsible_person(self, hall_id: str, name: str) -> None:
        if self.private is None:
            raise PermissionError("errata case has no private store")
        self._hall(hall_id)
        self.private["responsible_persons"][hall_id] = name
        self._record_private("responsible_person_updated", hall_id=hall_id)

    # ---------- evaluation ----------

    def _digest_usage(self) -> Dict[str, List[Tuple[str, str, str]]]:
        usage: Dict[str, List[Tuple[str, str, str]]] = {}
        for hall_id, hall in self.case["halls"].items():
            for sample in hall["samples"]:
                usage.setdefault(sample["digest"], []).append(
                    (hall_id, sample["round_id"], sample["sample_id"])
                )
        return usage

    @staticmethod
    def _sample_ordinal(sample_id: str) -> int:
        try:
            return int(sample_id.rsplit("-", 1)[1])
        except (IndexError, ValueError):
            return 0

    def _digest_owner(self, entries: Sequence[Tuple[str, str, str]]) -> Tuple[str, str, str]:
        # The earliest-recorded sample owns the digest.  A later hall presenting
        # the same screenshot is reusing it, not producing its own evidence.
        return min(entries, key=lambda item: self._sample_ordinal(item[2]))

    def _latest_revised(
        self, hall: Dict[str, Any], round_id: str, anchor_id: str
    ) -> Optional[Dict[str, Any]]:
        matching = [
            s
            for s in hall["submissions"]
            if s["kind"] == "revised"
            and s["round_id"] == round_id
            and anchor_id in s["segments"]
        ]
        return matching[-1] if matching else None

    def _original_submission(
        self, hall: Dict[str, Any], anchor_id: str
    ) -> Optional[Dict[str, Any]]:
        matching = [
            s
            for s in hall["submissions"]
            if s["kind"] == "original" and anchor_id in s["segments"]
        ]
        return matching[-1] if matching else None

    def _segment_receipt(
        self, hall: Dict[str, Any], round_id: str, anchor_id: str
    ) -> Optional[Dict[str, Any]]:
        matching = [
            r
            for r in hall["segment_receipts"]
            if r["round_id"] == round_id and r["anchor"] == anchor_id
        ]
        return matching[-1] if matching else None

    def _evaluate_anchor(
        self,
        hall: Dict[str, Any],
        anchor_spec: Dict[str, Any],
        round_obj: Dict[str, Any],
        usage: Dict[str, List[Tuple[str, str, str]]],
    ) -> Dict[str, Any]:
        anchor_id = anchor_spec["id"]
        old_text = anchor_spec["old_text"]
        new_text = anchor_spec["new_text"]
        deadline = _dt(round_obj.get("deadline"))
        sampling_end_value = round_obj.get("sampling_end")
        sampling_end = _dt(sampling_end_value)

        result: Dict[str, Any] = {
            "anchor": anchor_id,
            "old_text": old_text,
            "new_text": new_text,
            "status": None,
            "label": None,
        }

        def done(status: str, **extra: Any) -> Dict[str, Any]:
            result["status"] = status
            result["label"] = STATUS_LABELS[status]
            result.update(extra)
            return result

        if not hall.get("claimed_new_sentence", True):
            return done(NO_CLAIM)

        notice_received = any(
            anchor_id in receipt.get("anchors", [])
            for receipt in hall["notice_receipts"]
        )

        submission = self._latest_revised(hall, round_obj["round_id"], anchor_id)
        if submission is None:
            return done(NOTICE_ONLY if notice_received else NO_NOTICE)

        # A submission from a same-named but different screening never counts
        # for this round, regardless of how alike the text looks.
        if submission.get("screening_identity") != round_obj["screening_identity"]:
            return done(
                SEGMENT_OTHER_SCREENING,
                submission_version=submission["version"],
                submission_screening=submission.get("screening_identity"),
            )
        if submission["segments"].get(anchor_id) != new_text:
            return done(SEGMENT_NOT_COMPLIANT, submission_version=submission["version"])

        receipt = self._segment_receipt(hall, round_obj["round_id"], anchor_id)
        if receipt is None:
            return done(
                NOTICE_ONLY if notice_received else NO_NOTICE,
                submission_version=submission["version"],
            )
        if receipt.get("screening_identity") != round_obj["screening_identity"]:
            return done(
                SEGMENT_OTHER_SCREENING,
                submission_version=submission["version"],
                receipt_screening=receipt.get("screening_identity"),
            )
        if receipt["segment_text"] != new_text:
            return done(SEGMENT_NOT_COMPLIANT, submission_version=submission["version"])

        received_at = _dt(receipt["received_at"])
        if sampling_end is not None and received_at > sampling_end:
            return done(
                ARRIVAL_AFTER_SAMPLING,
                segment_received_at=receipt["received_at"],
                sampling_end=sampling_end_value,
            )
        if deadline is not None and received_at > deadline:
            return done(PAST_DEADLINE, segment_received_at=receipt["received_at"])

        # Segment is signed, compliant and on time; now we need on-screen proof.
        candidates = [
            s
            for s in hall["samples"]
            if s["round_id"] == round_obj["round_id"] and s["anchor"] == anchor_id
        ]
        if not candidates:
            return done(
                SEGMENT_NO_SCREEN,
                submission_version=submission["version"],
                segment_received_at=receipt["received_at"],
            )

        # Choose the best candidate: an authentic, onsite, compliant sample
        # taken in the valid window wins.  Otherwise report the most
        # informative failure from the latest sample.
        failures: List[Dict[str, Any]] = []
        for sample in candidates:
            failure = self._check_sample(
                hall["hall_id"],
                sample,
                round_obj,
                receipt,
                new_text,
                sampling_end,
                usage,
            )
            if failure is None:
                return done(
                    QUALIFIED,
                    submission_version=submission["version"],
                    submission_accepted_at=submission.get("accepted_at"),
                    segment_received_at=receipt["received_at"],
                    segment_packet_id=receipt.get("packet_id"),
                    sample_id=sample["sample_id"],
                    sampled_at=sample["sampled_at"],
                    sample_digest=sample["digest"],
                )
            failures.append(failure)
        latest = failures[-1]
        return done(
            latest["status"],
            submission_version=submission["version"],
            segment_received_at=receipt["received_at"],
            sample_id=latest.get("sample_id"),
            digest=latest.get("digest"),
        )

    def _check_sample(
        self,
        hall_id: str,
        sample: Dict[str, Any],
        round_obj: Dict[str, Any],
        receipt: Dict[str, Any],
        new_text: str,
        sampling_end: Optional[Any],
        usage: Dict[str, List[Tuple[str, str, str]]],
    ) -> Optional[Dict[str, Any]]:
        """Return None if the sample proves the on-screen fix, else a failure."""

        def fail(status: str) -> Dict[str, Any]:
            return {"status": status, "sample_id": sample["sample_id"], "digest": sample["digest"]}

        if sample.get("screening_identity") != round_obj["screening_identity"]:
            return fail(SCREENSHOT_OTHER_SCREENING)
        if sample.get("source_kind") == "forwarded":
            return fail(SCREENSHOT_FORWARDED)
        if not sample.get("authentic"):
            return fail(SCREENSHOT_UNAUTHENTIC)
        if sample.get("old_present"):
            return fail(OLD_STILL)
        if sample.get("observed_text") != new_text:
            return fail(SCREENSHOT_TEXT_MISMATCH)

        entries = usage.get(sample["digest"], [])
        owner = self._digest_owner(entries)
        if (hall_id, sample["round_id"]) != (owner[0], owner[1]):
            # Same screenshot already owned by another hall/round: do not let
            # it impersonate a second hall's on-screen proof.
            return fail(SCREENSHOT_SHARED)

        sampled_at = _dt(sample["sampled_at"])
        received_at = _dt(receipt["received_at"])
        if sampled_at < received_at:
            return fail(SAMPLED_BEFORE_ARRIVAL)
        end_value = sample.get("sampling_end")
        end = _dt(end_value) if end_value else sampling_end
        if end is not None and sampled_at > end:
            return fail(SAMPLED_AFTER_END)
        return None

    def evaluate_hall(
        self, hall_id: str, round_id: Optional[str] = None
    ) -> Dict[str, Any]:
        hall = self._hall(hall_id)
        round_obj = self._round(round_id)
        usage = self._digest_usage()
        anchors = [
            self._evaluate_anchor(hall, spec, round_obj, usage)
            for spec in self.case["anchors"]
        ]
        blockers = [a for a in anchors if a["status"] != QUALIFIED]
        if not hall.get("claimed_new_sentence", True):
            overall = NO_CLAIM
        elif hall.get("hold"):
            # A genuinely ambiguous case stays shelved as pending, even if the
            # mechanical evidence happens to line up.
            overall = HELD
        elif not blockers:
            overall = QUALIFIED
        else:
            # Prefer a real blocker over a mere missing screenshot, but report
            # the first non-qualified anchor's status for the hall board.
            overall = blockers[0]["status"]
        certifiable = (
            hall.get("claimed_new_sentence", True)
            and not blockers
            and not hall.get("hold")
        )
        return {
            "hall_id": hall_id,
            "public_name": hall["public_name"],
            "round_id": round_obj["round_id"],
            "screening_identity": round_obj["screening_identity"],
            "claimed_new_sentence": bool(hall.get("claimed_new_sentence", True)),
            "status": overall,
            "label": STATUS_LABELS.get(overall, overall),
            "certifiable": certifiable,
            "pending": overall in PENDING_STATUSES,
            "anchors": anchors,
        }

    def evaluate_round(self, round_id: Optional[str] = None) -> Dict[str, Any]:
        round_obj = self._round(round_id)
        halls = [
            self.evaluate_hall(hall_id, round_obj["round_id"])
            for hall_id in self.case["halls"]
        ]
        return {
            "round_id": round_obj["round_id"],
            "screening_identity": round_obj["screening_identity"],
            "deadline": round_obj.get("deadline"),
            "sampling_end": round_obj.get("sampling_end"),
            "halls": halls,
            "qualified": [h["hall_id"] for h in halls if h["certifiable"]],
            "pending": [h["hall_id"] for h in halls if h["pending"]],
        }

    # ---------- public errata notice and board ----------

    def build_errata_notice(
        self, hall_id: str, round_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """A public notice covering only the errata anchors.

        Completeness requires both the original and revised incoming materials.
        Drafts and responsible-person names never appear.
        """
        hall = self._hall(hall_id)
        round_obj = self._round(round_id)
        evaluation = self.evaluate_hall(hall_id, round_obj["round_id"])
        by_anchor = {a["anchor"]: a for a in evaluation["anchors"]}
        items: List[Dict[str, Any]] = []
        for spec in self.case["anchors"]:
            anchor_id = spec["id"]
            original = self._original_submission(hall, anchor_id)
            revised = self._latest_revised(hall, round_obj["round_id"], anchor_id)
            if original is None or revised is None:
                raise ErrataError(
                    f"errata for {hall_id}/{anchor_id} is incomplete: "
                    "both original and revised incoming materials are required"
                )
            item = {
                "anchor": anchor_id,
                "original_text": original["segments"][anchor_id],
                "original_handed_at": original["handed_at"],
                "original_accepted_at": original.get("accepted_at"),
                "corrected_text": revised["segments"][anchor_id],
                "status": by_anchor[anchor_id]["status"],
                "label": by_anchor[anchor_id]["label"],
            }
            if by_anchor[anchor_id]["status"] == QUALIFIED:
                item["segment_received_at"] = by_anchor[anchor_id]["segment_received_at"]
                item["sample_id"] = by_anchor[anchor_id].get("sample_id")
            items.append(item)
        return {
            "case_id": self.case["case_id"],
            "source_hall": self.case["source_hall"],
            "hall_id": hall_id,
            "public_name": hall["public_name"],
            "round_id": round_obj["round_id"],
            "screening_identity": round_obj["screening_identity"],
            "created_at": utc_now(),
            "anchors": items,
        }

    def public_board(self, round_id: Optional[str] = None) -> List[Dict[str, Any]]:
        round_obj = self._round(round_id)
        board = []
        for hall_id in self.case["halls"]:
            evaluation = self.evaluate_hall(hall_id, round_obj["round_id"])
            board.append(
                {
                    "hall_id": hall_id,
                    "public_name": evaluation["public_name"],
                    "display": evaluation["label"],
                    # "已修" appears only for a qualifying on-screen sample.
                    "fixed": evaluation["status"] == QUALIFIED,
                    "pending": evaluation["pending"],
                }
            )
        return board

    # ---------- certificates ----------

    def _next_certificate_id(self, hall_id: str) -> str:
        self.case["certificate_seq"] += 1
        token = "".join(ch for ch in hall_id.upper() if ch.isalnum()) or "HALL"
        return f"CERT-{token}-{self.case['certificate_seq']:04d}"

    def _certificate_for_round(self, hall_id: str, round_id: str) -> Optional[Dict[str, Any]]:
        for cert in self.case["certificates"].values():
            if cert["hall_id"] == hall_id and cert["round_id"] == round_id:
                return cert
        return None

    def certify_hall(
        self,
        hall_id: str,
        round_id: Optional[str] = None,
        *,
        issued_at: Optional[str] = None,
        mode: str = "individual",
        batch_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Issue a formal completion certificate for one hall and round.

        Raises :class:`NotCertifiable` unless every errata anchor has a
        compliant replacement segment plus an authentic on-screen sample.  A
        duplicate certificate for the same hall+round is returned unchanged, so
        re-running never rewrites history.
        """
        evaluation = self.evaluate_hall(hall_id, round_id)
        existing = self._certificate_for_round(hall_id, evaluation["round_id"])
        if existing is not None:
            return deepcopy(existing)

        if not evaluation["certifiable"]:
            shared = [
                a for a in evaluation["anchors"] if a["status"] == SCREENSHOT_SHARED
            ]
            if shared:
                raise ScreenshotShared(evaluation, [shared[0].get("sample_id", "")])
            raise NotCertifiable(evaluation)

        certificate_id = self._next_certificate_id(hall_id)
        body: Dict[str, Any] = {
            "schema": CERTIFICATE_SCHEMA,
            "certificate_id": certificate_id,
            "case_id": self.case["case_id"],
            "hall_id": hall_id,
            "public_name": evaluation["public_name"],
            "round_id": evaluation["round_id"],
            "screening_identity": evaluation["screening_identity"],
            "issued_at": issued_at or utc_now(),
            "mode": mode,
            "batch_id": batch_id,
            "basis": {
                "deadline": self.case["rounds"][evaluation["round_id"]].get("deadline"),
                "sampling_end": self.case["rounds"][evaluation["round_id"]].get("sampling_end"),
                "anchors": [
                    {
                        "anchor": a["anchor"],
                        "old_text": a["old_text"],
                        "new_text": a["new_text"],
                        "submission_version": a.get("submission_version"),
                        "segment_received_at": a.get("segment_received_at"),
                        "segment_packet_id": a.get("segment_packet_id"),
                        "sample_id": a.get("sample_id"),
                        "sampled_at": a.get("sampled_at"),
                        "sample_digest": a.get("sample_digest"),
                    }
                    for a in evaluation["anchors"]
                ],
            },
        }
        certificate_hash = body_hash(body)
        certificate = dict(body)
        certificate["certificate_hash"] = certificate_hash

        self.case["certificates"][certificate_id] = certificate
        self.ledger[certificate_id] = {
            "certificate_hash": certificate_hash,
            "hall_id": hall_id,
            "round_id": evaluation["round_id"],
            "screening_identity": evaluation["screening_identity"],
            "mode": mode,
            "batch_id": batch_id,
            "issued_at": certificate["issued_at"],
        }
        write_json(self.cert_dir / f"{certificate_id}.json", certificate)
        self._record(
            "certificate_issued",
            certificate_id=certificate_id,
            hall_id=hall_id,
            round_id=evaluation["round_id"],
            mode=mode,
            certificate_hash=certificate_hash,
        )
        self.save()
        return deepcopy(certificate)

    def closeout_round(
        self,
        round_id: Optional[str] = None,
        *,
        closed_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Batch closeout: one list for all halls that are actually qualified.

        Halls that are not yet complete are listed as pending for review.  Late
        submissions from an unrelated hall therefore do not delay the others'
        certificates, and a hall that is already qualified but submits later
        still keeps its originally issued certificate.
        """
        round_obj = self._round(round_id)
        rid = round_obj["round_id"]
        evaluation = self.evaluate_round(rid)
        self.case["batch_seq"] += 1
        batch_id = f"BATCH-{self.case['batch_seq']:04d}"

        issued: List[str] = []
        already: List[str] = []
        pending: List[Dict[str, Any]] = []
        for hall_eval in evaluation["halls"]:
            hall_id = hall_eval["hall_id"]
            if hall_eval["certifiable"]:
                existing = self._certificate_for_round(hall_id, rid)
                if existing is not None:
                    already.append(existing["certificate_id"])
                    continue
                cert = self.certify_hall(
                    hall_id, rid, mode="batch", batch_id=batch_id
                )
                issued.append(cert["certificate_id"])
            elif hall_eval["status"] == NO_CLAIM:
                # A hall that never claimed the new sentence is not "pending".
                continue
            else:
                pending.append(
                    {
                        "hall_id": hall_id,
                        "public_name": hall_eval["public_name"],
                        "status": hall_eval["status"],
                        "label": hall_eval["label"],
                    }
                )

        closeout = {
            "schema": BATCH_SCHEMA,
            "batch_id": batch_id,
            "case_id": self.case["case_id"],
            "round_id": rid,
            "screening_identity": round_obj["screening_identity"],
            "closed_at": closed_at or utc_now(),
            "certificates_issued": issued,
            "certificates_already_issued": already,
            "pending": pending,
            "qualified_hall_ids": evaluation["qualified"],
        }
        write_json(self.closeout_dir / f"{batch_id}.json", closeout)
        round_obj["status"] = "closed"
        round_obj["closed_at"] = closeout["closed_at"]
        self._record(
            "round_closeout",
            batch_id=batch_id,
            round_id=rid,
            issued=issued,
            pending=[p["hall_id"] for p in pending],
        )
        self.save()
        return closeout

    # ---------- verification and receipts ----------

    def verify_certificate(self, certificate_id: str) -> Dict[str, Any]:
        """Re-verify an issued certificate against its original identity.

        The certificate body hash must still match the ledger, and every
        evidence reference (submission version, replacement receipt, sample
        digest/text/time) must still match the append-only record.  This is how
        a previously issued certificate is shown never to have been swapped for
        a later round's text.
        """
        certificate = self.case["certificates"].get(certificate_id)
        if certificate is None:
            disk = self.cert_dir / f"{certificate_id}.json"
            if not disk.exists():
                raise KeyError(f"unknown certificate: {certificate_id}")
            certificate = read_json(disk)
        certificate = deepcopy(certificate)
        stored_hash = certificate.pop("certificate_hash", None)
        recomputed = body_hash(certificate)
        certificate["certificate_hash"] = stored_hash
        ledger = self.ledger.get(certificate_id, {})
        checks: List[Dict[str, Any]] = []

        def add(name: str, ok: bool, detail: Any = None) -> None:
            checks.append({"name": name, "ok": bool(ok), "detail": detail})

        add("body_hash_matches", recomputed == stored_hash, recomputed)
        add("ledger_hash_matches", ledger.get("certificate_hash") == stored_hash)
        add(
            "round_identity_matches",
            ledger.get("round_id") == certificate["round_id"]
            and ledger.get("screening_identity") == certificate["screening_identity"],
        )

        hall = self.case["halls"].get(certificate["hall_id"])
        basis = certificate["basis"]["anchors"]
        if hall is None:
            add("hall_present", False)
        else:
            add("hall_present", True)
            for item in basis:
                anchor_id = item["anchor"]
                sample = next(
                    (
                        s
                        for s in hall["samples"]
                        if s["sample_id"] == item["sample_id"]
                    ),
                    None,
                )
                receipt = self._segment_receipt(
                    hall, certificate["round_id"], anchor_id
                )
                submission = next(
                    (
                        s
                        for s in hall["submissions"]
                        if s["version"] == item["submission_version"]
                    ),
                    None,
                )
                add(
                    f"{anchor_id}:sample_unchanged",
                    sample is not None
                    and sample["digest"] == item["sample_digest"]
                    and sample["observed_text"] == item["new_text"]
                    and sample["sampled_at"] == item["sampled_at"],
                )
                add(
                    f"{anchor_id}:receipt_unchanged",
                    receipt is not None
                    and receipt["received_at"] == item["segment_received_at"],
                )
                add(
                    f"{anchor_id}:submission_unchanged",
                    submission is not None
                    and submission["round_id"] == certificate["round_id"]
                    and submission["segments"].get(anchor_id) == item["new_text"],
                )
        return {
            "certificate_id": certificate_id,
            "ok": all(c["ok"] for c in checks),
            "checks": checks,
        }

    def public_case_receipt(self) -> Dict[str, Any]:
        """A public receipt of the whole case.

        Contains no private drafts, no responsible-person names and no image
        references.  Earlier certificates keep their original identity.
        """
        public_certs = []
        for cert in self.case["certificates"].values():
            public_certs.append(
                {
                    "certificate_id": cert["certificate_id"],
                    "hall_id": cert["hall_id"],
                    "public_name": cert["public_name"],
                    "round_id": cert["round_id"],
                    "screening_identity": cert["screening_identity"],
                    "issued_at": cert["issued_at"],
                    "mode": cert["mode"],
                    "batch_id": cert.get("batch_id"),
                    "certificate_hash": cert["certificate_hash"],
                }
            )
        return {
            "schema": RECEIPT_SCHEMA,
            "case_id": self.case["case_id"],
            "source_hall": self.case["source_hall"],
            "created_at": utc_now(),
            "rounds": [
                {
                    "round_id": rid,
                    "screening_identity": self.case["rounds"][rid]["screening_identity"],
                    "deadline": self.case["rounds"][rid].get("deadline"),
                    "sampling_end": self.case["rounds"][rid].get("sampling_end"),
                    "status": self.case["rounds"][rid]["status"],
                }
                for rid in self.case["round_order"]
            ],
            "certificates": public_certs,
            "history": deepcopy(self.case["history"]),
        }

    def write_public_receipt(self, path: str | Path) -> Dict[str, Any]:
        receipt = self.public_case_receipt()
        write_json(Path(path), receipt)
        return receipt

