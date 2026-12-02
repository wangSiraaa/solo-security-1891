"""Tests for the errata / completion-certificate workflow."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from collab_editor.errata import (
    ARRIVAL_AFTER_SAMPLING,
    HELD,
    NO_CLAIM,
    NOTICE_ONLY,
    OLD_STILL,
    PAST_DEADLINE,
    QUALIFIED,
    SAMPLED_AFTER_END,
    SAMPLED_BEFORE_ARRIVAL,
    SCREENSHOT_FORWARDED,
    SCREENSHOT_OTHER_SCREENING,
    SCREENSHOT_SHARED,
    SCREENSHOT_TEXT_MISMATCH,
    SEGMENT_NOT_COMPLIANT,
    SEGMENT_OTHER_SCREENING,
    SEGMENT_NO_SCREEN,
    ErrataCase,
    NotCertifiable,
)

OLD = "潮水退回桥下。"
NEW = "潮水漫过桥下。"

# Timestamps: original handed before notice, revised after notice, replacement
# arrives on the screening day, sample taken after arrival and before the end.
ORIG_HAND = "2026-12-01T10:00:00+00:00"
ORIG_ACCEPT = "2026-12-01T11:00:00+00:00"
NOTICE_AT = "2026-12-01T12:00:00+00:00"
REV_HAND = "2026-12-02T08:00:00+00:00"
REV_ACCEPT = "2026-12-02T09:00:00+00:00"
ARRIVED = "2026-12-02T18:00:00+00:00"
SAMPLED = "2026-12-02T19:30:00+00:00"
DEADLINE = "2026-12-03T00:00:00+00:00"
SAMPLING_END = "2026-12-04T00:00:00+00:00"


class ErrataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="errata-test-"))
        self.case = ErrataCase.create(
            self.tmp / "case",
            case_id="CASE-1",
            source_hall="source",
            anchors=[("A1", OLD, NEW)],
        )
        self.round = self.case.add_round(
            "hall-a 2026-12-02 evening",
            deadline=DEADLINE,
            sampling_end=SAMPLING_END,
        )
        self.rid = self.round["round_id"]

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- helpers -------------------------------------------------------

    def submit_pair(self, hall_id: str, *, new_text: str = NEW, revised_identity=None):
        self.case.record_submission(
            hall_id,
            self.rid,
            kind="original",
            segments={"A1": OLD},
            handed_at=ORIG_HAND,
            accepted_at=ORIG_ACCEPT,
        )
        self.case.record_notice_receipt(hall_id, received_at=NOTICE_AT)
        self.case.record_submission(
            hall_id,
            self.rid,
            kind="revised",
            segments={"A1": new_text},
            handed_at=REV_HAND,
            accepted_at=REV_ACCEPT,
            screening_identity=revised_identity,
        )

    def receive_segment(
        self, hall_id: str, *, text: str = NEW, at: str = ARRIVED, identity=None
    ):
        return self.case.record_segment_receipt(
            hall_id,
            self.rid,
            "A1",
            segment_text=text,
            received_at=at,
            screening_identity=identity,
        )

    def sample(
        self,
        hall_id: str,
        *,
        observed: str = NEW,
        at: str = SAMPLED,
        authentic: bool = True,
        digest=None,
        identity=None,
        old_present: bool = False,
        source_kind: str = "onsite",
    ):
        return self.case.record_sample(
            hall_id,
            self.rid,
            "A1",
            observed_text=observed,
            sampled_at=at,
            authentic=authentic,
            digest=digest,
            screening_identity=identity,
            old_present=old_present,
            source_kind=source_kind,
        )

    def fully_good(self, hall_id: str, *, digest=None):
        self.submit_pair(hall_id)
        self.receive_segment(hall_id)
        return self.sample(hall_id, digest=digest)

    # -- notice vs. segment vs. screen ---------------------------------

    def test_notice_alone_never_shows_fixed(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.case.record_submission(
            "jia", self.rid, kind="original", segments={"A1": OLD},
            handed_at=ORIG_HAND, accepted_at=ORIG_ACCEPT,
        )
        self.case.record_notice_receipt("jia", received_at=NOTICE_AT)
        # Revised materials also present, but no replacement segment arrived.
        self.case.record_submission(
            "jia", self.rid, kind="revised", segments={"A1": NEW},
            handed_at=REV_HAND, accepted_at=REV_ACCEPT,
        )
        evaluation = self.case.evaluate_hall("jia")
        self.assertEqual(evaluation["status"], NOTICE_ONLY)
        board = self.case.public_board()
        self.assertFalse(board[0]["fixed"])
        self.assertNotEqual(board[0]["display"], "已修")
        with self.assertRaises(NotCertifiable):
            self.case.certify_hall("jia")

    def test_full_evidence_is_qualified(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.fully_good("jia")
        evaluation = self.case.evaluate_hall("jia")
        self.assertEqual(evaluation["status"], QUALIFIED)
        self.assertTrue(evaluation["certifiable"])
        entry = evaluation["anchors"][0]
        self.assertEqual(entry["segment_received_at"], ARRIVED)
        self.assertEqual(entry["sampled_at"], SAMPLED)

    def test_segment_received_but_not_on_screen_is_not_fixed(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.submit_pair("jia")
        self.receive_segment("jia")
        evaluation = self.case.evaluate_hall("jia")
        self.assertEqual(evaluation["status"], SEGMENT_NO_SCREEN)
        self.assertNotEqual(self.case.public_board()[0]["display"], "已修")
        with self.assertRaises(NotCertifiable):
            self.case.certify_hall("jia")

    def test_forwarded_old_screenshot_does_not_count(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.submit_pair("jia")
        self.receive_segment("jia")
        self.sample("jia", source_kind="forwarded")
        self.assertEqual(
            self.case.evaluate_hall("jia")["status"], SCREENSHOT_FORWARDED
        )
        with self.assertRaises(NotCertifiable):
            self.case.certify_hall("jia")

    def test_sample_before_segment_arrival_does_not_count(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.submit_pair("jia")
        self.receive_segment("jia")
        # Screenshot taken before the replacement actually arrived.
        self.sample("jia", at="2026-12-02T17:30:00+00:00")
        self.assertEqual(
            self.case.evaluate_hall("jia")["status"], SAMPLED_BEFORE_ARRIVAL
        )
        with self.assertRaises(NotCertifiable):
            self.case.certify_hall("jia")

    def test_arrival_after_sampling_end_does_not_count(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.submit_pair("jia")
        self.receive_segment("jia", at="2026-12-05T00:00:00+00:00")
        self.sample("jia", at="2026-12-04T00:30:00+00:00")
        self.assertEqual(
            self.case.evaluate_hall("jia")["status"], ARRIVAL_AFTER_SAMPLING
        )
        with self.assertRaises(NotCertifiable):
            self.case.certify_hall("jia")

    def test_sample_after_sampling_end_does_not_count(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.submit_pair("jia")
        self.receive_segment("jia")
        self.sample("jia", at="2026-12-05T00:00:00+00:00")
        self.assertEqual(
            self.case.evaluate_hall("jia")["status"], SAMPLED_AFTER_END
        )

    def test_old_sentence_still_on_screen_is_not_fixed(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.submit_pair("jia")
        self.receive_segment("jia")
        self.sample("jia", old_present=True)
        self.assertEqual(self.case.evaluate_hall("jia")["status"], OLD_STILL)
        with self.assertRaises(NotCertifiable):
            self.case.certify_hall("jia")

    def test_screen_text_mismatch_is_not_fixed(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.submit_pair("jia")
        self.receive_segment("jia")
        self.sample("jia", observed="潮水涌过桥下。")
        self.assertEqual(
            self.case.evaluate_hall("jia")["status"], SCREENSHOT_TEXT_MISMATCH
        )

    def test_unauthentic_screenshot_is_not_fixed(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.submit_pair("jia")
        self.receive_segment("jia")
        self.sample("jia", authentic=False)
        self.assertFalse(self.case.evaluate_hall("jia")["certifiable"])

    def test_segment_text_not_new_is_not_compliant(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.submit_pair("jia")
        self.receive_segment("jia", text="潮水涌过桥下。")
        self.assertEqual(
            self.case.evaluate_hall("jia")["status"], SEGMENT_NOT_COMPLIANT
        )

    def test_deadline_enforced(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.submit_pair("jia")
        self.receive_segment("jia", at="2026-12-03T06:00:00+00:00")
        self.sample("jia", at="2026-12-03T07:00:00+00:00")
        self.assertEqual(
            self.case.evaluate_hall("jia")["status"], PAST_DEADLINE
        )

    # -- same-name different screening ---------------------------------

    def test_same_named_other_screening_never_counts(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.submit_pair("jia")
        self.receive_segment("jia")
        self.sample("jia")
        self.assertTrue(self.case.evaluate_hall("jia")["certifiable"])

        # Revised materials and replacement from a same-titled other screening.
        self.case.add_hall("yi", "乙馆")
        self.submit_pair("yi", revised_identity="hall-b 2026-12-02 evening")
        self.receive_segment("yi", identity="hall-b 2026-12-02 evening")
        self.sample("yi", identity="hall-b 2026-12-02 evening")
        evaluation = self.case.evaluate_hall("yi")
        self.assertEqual(evaluation["status"], SEGMENT_OTHER_SCREENING)
        self.assertFalse(evaluation["certifiable"])

    def test_screenshot_from_other_screening_never_counts(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.submit_pair("jia")
        self.receive_segment("jia")
        self.sample("jia", identity="hall-z 2026-12-02 evening")
        self.assertEqual(
            self.case.evaluate_hall("jia")["status"], SCREENSHOT_OTHER_SCREENING
        )

    # -- the two-round, first-evidence-retained story ------------------

    def test_two_rounds_old_certificate_not_replaced_by_new_text(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.case.add_hall("yi", "乙馆")
        # Round 1: both halls have genuine on-site proof.
        self.fully_good("jia", digest="img-jia-r1")
        self.fully_good("yi", digest="img-yi-r1")
        cert_jia_1 = self.case.certify_hall("jia")
        cert_yi_1 = self.case.certify_hall("yi")

        # Round 2: same name, genuinely a different screening.
        round2 = self.case.add_round(
            "hall-a 2026-12-03 evening",
            deadline="2026-12-04T00:00:00+00:00",
            sampling_end="2026-12-05T00:00:00+00:00",
        )
        rid2 = round2["round_id"]

        # 甲 truly re-receives the correct sentence this round.
        for hall, digest in (("jia", "img-jia-r2"), ("yi", "img-yi-r2")):
            self.case.record_submission(
                hall, rid2, kind="revised", segments={"A1": NEW},
                handed_at="2026-12-03T08:00:00+00:00",
                accepted_at="2026-12-03T09:00:00+00:00",
            )
            self.case.record_segment_receipt(
                hall, rid2, "A1", segment_text=NEW,
                received_at="2026-12-03T18:00:00+00:00",
            )
            self.case.record_sample(
                hall, rid2, "A1", observed_text=NEW,
                sampled_at="2026-12-03T19:30:00+00:00",
                authentic=True, digest=digest,
            )
        # But 乙 actually screened a same-name different screening: its round-2
        # material is stamped as a different identity, and its screenshot still
        # shows the old sentence.
        self.case.record_submission(
            "yi", rid2, kind="revised", segments={"A1": NEW},
            handed_at="2026-12-03T08:00:00+00:00",
            accepted_at="2026-12-03T09:00:00+00:00",
            screening_identity="hall-b 2026-12-03 evening",
        )
        self.case.record_segment_receipt(
            "yi", rid2, "A1", segment_text=NEW,
            received_at="2026-12-03T18:00:00+00:00",
            screening_identity="hall-b 2026-12-03 evening",
        )
        self.case.record_sample(
            "yi", rid2, "A1", observed_text=NEW,
            sampled_at="2026-12-03T19:30:00+00:00",
            authentic=True, digest="img-yi-r2",
            screening_identity="hall-b 2026-12-03 evening",
            old_present=True,
        )

        self.assertTrue(self.case.evaluate_hall("jia", rid2)["certifiable"])
        self.assertFalse(self.case.evaluate_hall("yi", rid2)["certifiable"])

        cert_jia_2 = self.case.certify_hall("jia", rid2)
        with self.assertRaises(NotCertifiable):
            self.case.certify_hall("yi", rid2)

        # The first-round certificates are unchanged and still verify.
        self.assertNotEqual(cert_jia_1["certificate_id"], cert_jia_2["certificate_id"])
        self.assertEqual(cert_jia_1["round_id"], self.rid)
        self.assertEqual(cert_jia_2["round_id"], rid2)
        self.assertTrue(self.case.verify_certificate(cert_jia_1["certificate_id"])["ok"])
        self.assertTrue(self.case.verify_certificate(cert_yi_1["certificate_id"])["ok"])

    # -- duplicate screenshot across halls -----------------------------

    def test_shared_screenshot_cannot_certify_two_halls(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.case.add_hall("yi", "乙馆")
        self.submit_pair("jia")
        self.receive_segment("jia")
        self.submit_pair("yi")
        self.receive_segment("yi")
        # Both present the identical screenshot digest.
        self.sample("jia", digest="same-image")
        self.sample("yi", digest="same-image")

        # Earliest-recorded owns it; the other is flagged as shared.
        jia = self.case.evaluate_hall("jia")
        yi = self.case.evaluate_hall("yi")
        self.assertTrue(jia["certifiable"])
        self.assertEqual(yi["status"], SCREENSHOT_SHARED)
        self.assertTrue(yi["pending"])
        self.case.certify_hall("jia")
        with self.assertRaises(NotCertifiable):
            self.case.certify_hall("yi")

    # -- batch closeout vs. individual issue ---------------------------

    def test_batch_closeout_lists_pending_without_blocking_qualified(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.case.add_hall("yi", "乙馆")
        self.case.add_hall("bing", "丙馆")
        self.fully_good("jia")
        self.fully_good("yi")
        # 丙 has only received the notice.
        self.case.record_notice_receipt("bing", received_at=NOTICE_AT)

        closeout = self.case.closeout_round(self.rid)
        self.assertEqual(set(closeout["qualified_hall_ids"]), {"jia", "yi"})
        self.assertEqual(len(closeout["certificates_issued"]), 2)
        pending_ids = {p["hall_id"] for p in closeout["pending"]}
        self.assertEqual(pending_ids, {"bing"})
        # Qualified halls already have their certificates.
        for hall_id in ("jia", "yi"):
            self.assertIsNotNone(self.case._certificate_for_round(hall_id, self.rid))

    def test_late_unrelated_hall_does_not_invalidate_earlier_certificate(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.case.add_hall("yi", "乙馆")
        self.fully_good("jia")
        self.fully_good("yi")
        early = self.case.certify_hall("jia")
        early_hash = early["certificate_hash"]
        # An unrelated hall submits very late; 甲's certificate is untouched.
        self.case.add_hall("bing", "丙馆")
        self.case.record_notice_receipt("bing", received_at="2026-12-10T00:00:00+00:00")
        self.fully_good("bing")
        self.assertTrue(self.case.verify_certificate(early["certificate_id"])["ok"])
        self.assertEqual(
            self.case.case["certificates"][early["certificate_id"]]["certificate_hash"],
            early_hash,
        )

    # -- no-claim halls ------------------------------------------------

    def test_hall_that_never_claimed_is_not_fixed_and_not_pending(self) -> None:
        self.case.add_hall("plain", "无改馆", claimed_new_sentence=False)
        evaluation = self.case.evaluate_hall("plain")
        self.assertEqual(evaluation["status"], NO_CLAIM)
        self.assertFalse(evaluation["certifiable"])
        board = self.case.public_board()
        self.assertFalse(board[0]["fixed"])
        # A no-claim hall is not a "pending" blocker in closeout.
        closeout = self.case.closeout_round(self.rid)
        self.assertEqual(closeout["pending"], [])

    # -- ambiguous holds -----------------------------------------------

    def test_held_hall_is_pending_and_not_certified(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.fully_good("jia")
        self.case.hold_for_review("jia", "screenshot authenticity under review")
        evaluation = self.case.evaluate_hall("jia")
        self.assertEqual(evaluation["status"], HELD)
        self.assertTrue(evaluation["pending"])
        with self.assertRaises(NotCertifiable):
            self.case.certify_hall("jia")
        self.case.release_hold("jia")
        self.assertTrue(self.case.evaluate_hall("jia")["certifiable"])

    # -- privacy and history -------------------------------------------

    def test_private_drafts_and_names_never_appear_in_public_receipt(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.fully_good("jia")
        self.case.set_private_draft("jia", "A1", "PRIVATE-DRAFT-991")
        self.case.set_responsible_person("jia", "负责人-张三")
        self.case.certify_hall("jia")
        receipt = self.case.public_case_receipt()
        blob = json.dumps(receipt, ensure_ascii=False)
        self.assertNotIn("PRIVATE-DRAFT-991", blob)
        self.assertNotIn("负责人-张三", blob)
        self.assertNotIn("private", blob.lower())
        self.assertNotIn("responsible", blob.lower())
        self.assertTrue(receipt["certificates"])

    def test_errata_notice_requires_both_original_and_revised(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.case.record_submission(
            "jia", self.rid, kind="original", segments={"A1": OLD},
            handed_at=ORIG_HAND, accepted_at=ORIG_ACCEPT,
        )
        with self.assertRaises(Exception):
            self.case.build_errata_notice("jia")

    def test_errata_notice_reports_wrong_original_and_arrival(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.fully_good("jia")
        notice = self.case.build_errata_notice("jia")
        item = notice["anchors"][0]
        self.assertEqual(item["original_text"], OLD)
        self.assertEqual(item["original_handed_at"], ORIG_HAND)
        self.assertEqual(item["corrected_text"], NEW)
        self.assertEqual(item["segment_received_at"], ARRIVED)
        self.assertEqual(item["status"], QUALIFIED)

    def test_verify_detects_tampered_certificate(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.fully_good("jia")
        cert = self.case.certify_hall("jia")
        # Tamper with the stored basis: certificate must no longer verify.
        self.case.case["certificates"][cert["certificate_id"]]["basis"]["anchors"][0][
            "new_text"
        ] = "被换过的字。"
        result = self.case.verify_certificate(cert["certificate_id"])
        self.assertFalse(result["ok"])

    def test_certificate_is_idempotent(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.fully_good("jia")
        first = self.case.certify_hall("jia")
        second = self.case.certify_hall("jia")
        self.assertEqual(first["certificate_id"], second["certificate_id"])
        self.assertEqual(first["certificate_hash"], second["certificate_hash"])

    def test_reopen_case_from_disk(self) -> None:
        self.case.add_hall("jia", "甲馆")
        self.fully_good("jia")
        cert = self.case.certify_hall("jia")
        reopened = ErrataCase(self.case.root)
        self.assertTrue(reopened.verify_certificate(cert["certificate_id"])["ok"])
        self.assertEqual(reopened.evaluate_hall("jia")["status"], QUALIFIED)


if __name__ == "__main__":
    unittest.main()
