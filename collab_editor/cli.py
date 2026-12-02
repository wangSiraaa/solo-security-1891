"""Command-line interface for the local collaborative editor."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .privacy import assert_clean, safe_json_dumps, scan_for_leaks
from .workspace import Workspace


def _print_json(value: Any) -> None:
    print(safe_json_dumps(value), end="")


def _anchors_from_args(values: Optional[Sequence[str]]) -> List[Tuple[str, str]]:
    anchors: List[Tuple[str, str]] = []
    for value in values or []:
        if "=" not in value:
            raise argparse.ArgumentTypeError("anchor must be ID=TEXT")
        anchor_id, text = value.split("=", 1)
        anchors.append((anchor_id, text))
    if not anchors:
        raise argparse.ArgumentTypeError("at least one --anchor is required")
    return anchors


def _run_errata(args: argparse.Namespace) -> int:
    from .errata import ErrataCase, NotCertifiable

    if args.command == "errata-init":
        case = ErrataCase.create(
            args.root,
            case_id=args.case_id,
            source_hall=args.source_hall,
            anchors=_errata_anchors(args.anchor),
        )
        _print_json({"status": "created", "root": str(case.root), "case_id": args.case_id})
        return 0

    case = ErrataCase(args.root)

    if args.command == "errata-hall":
        hall = case.add_hall(
            args.hall, args.name, claimed_new_sentence=not args.no_claim
        )
        _print_json({"status": "hall_registered", "hall_id": hall["hall_id"],
                     "public_name": hall["public_name"]})
        return 0

    if args.command == "errata-round":
        rnd = case.add_round(
            args.identity, deadline=args.deadline, sampling_end=args.sampling_end
        )
        _print_json(rnd)
        return 0

    if args.command == "errata-submission":
        sub = case.record_submission(
            args.hall,
            args.round,
            kind=args.kind,
            segments=_errata_segments(args.segment),
            handed_at=args.handed_at,
            accepted_at=args.accepted_at,
            screening_identity=args.identity,
        )
        _print_json(sub)
        return 0

    if args.command == "errata-notice":
        receipt = case.record_notice_receipt(
            args.hall, received_at=args.received_at, anchors=args.anchor
        )
        _print_json({"status": "notice_recorded", **receipt})
        return 0

    if args.command == "errata-segment":
        receipt = case.record_segment_receipt(
            args.hall,
            args.round,
            args.anchor,
            segment_text=args.text,
            received_at=args.received_at,
            screening_identity=args.identity,
        )
        _print_json({"status": "segment_arrived", **receipt})
        return 0

    if args.command == "errata-sample":
        sample = case.record_sample(
            args.hall,
            args.round,
            args.anchor,
            observed_text=args.observed,
            sampled_at=args.sampled_at,
            authentic=args.authentic,
            screening_identity=args.identity,
            source_kind="forwarded" if args.forwarded else "onsite",
            old_present=args.old_present,
            digest=args.digest,
            image_ref=args.image_ref,
        )
        _print_json({"status": "sample_recorded", **sample})
        return 0

    if args.command == "errata-board":
        _print_json({"board": case.public_board(args.round)})
        return 0

    if args.command == "errata-evaluate":
        if args.hall:
            _print_json(case.evaluate_hall(args.hall, args.round))
        else:
            _print_json(case.evaluate_round(args.round))
        return 0

    if args.command == "errata-notice-sheet":
        _print_json(case.build_errata_notice(args.hall, args.round))
        return 0

    if args.command == "errata-certify":
        try:
            cert = case.certify_hall(args.hall, args.round, issued_at=args.issued_at)
        except NotCertifiable as exc:
            _print_json({"status": "refused", "evaluation": exc.evaluation})
            return 5
        _print_json({"status": "certified", **cert})
        return 0

    if args.command == "errata-closeout":
        _print_json(case.closeout_round(args.round))
        return 0

    if args.command == "errata-hold":
        if args.release:
            case.release_hold(args.hall)
            _print_json({"status": "released", "hall_id": args.hall})
        else:
            case.hold_for_review(args.hall, args.reason or "manual review")
            _print_json({"status": "held", "hall_id": args.hall})
        return 0

    if args.command == "errata-verify":
        result = case.verify_certificate(args.certificate)
        _print_json(result)
        return 0 if result["ok"] else 6

    if args.command == "errata-receipt":
        receipt = case.write_public_receipt(args.out)
        _print_json({"status": "written", "out": args.out,
                     "certificates": len(receipt["certificates"])})
        return 0

    if args.command == "errata-private":
        changed = []
        if args.draft is not None:
            if not args.anchor:
                raise SystemExit("--draft requires --anchor")
            case.set_private_draft(args.hall, args.anchor, args.draft)
            changed.append("draft")
        if args.responsible is not None:
            case.set_responsible_person(args.hall, args.responsible)
            changed.append("responsible")
        _print_json({"status": "private_updated", "fields": changed})
        return 0

    raise SystemExit(f"unhandled errata command {args.command}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="collab-editor")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="initialize a workspace")
    p.add_argument("--root", required=True)
    p.add_argument("--role", choices=["museum", "coop"], default="museum")
    p.add_argument("--author", required=True)
    p.add_argument("--anchor", action="append", help="public anchor, e.g. A1=正文")
    p.add_argument("--force", action="store_true")

    p = sub.add_parser("deliver", help="deliver an autonomous public history to coop")
    p.add_argument("--from", dest="source", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--packet")

    p = sub.add_parser("text", help="print current public text")
    p.add_argument("--root", required=True)

    p = sub.add_parser("edit", help="make a public edit or a museum mixed edit")
    p.add_argument("--root", required=True)
    p.add_argument("--anchor", required=True)
    p.add_argument("--text", required=True, help="replacement text")
    p.add_argument("--old")
    p.add_argument("--start", type=int)
    p.add_argument("--end", type=int)
    p.add_argument("--occurrence", type=int, default=0)
    p.add_argument("--mixed-note", help="museum-only note to update in one mixed transaction")
    p.add_argument("--note-id", help="existing private annotation to revise in the mixed transaction")
    p.add_argument("--note-placement", choices=["before", "after"], default="before")

    p = sub.add_parser("note", help="add a pure museum-private annotation")
    p.add_argument("--root", required=True)
    p.add_argument("--anchor", required=True)
    p.add_argument("--text", required=True)
    p.add_argument("--placement", choices=["before", "after"], default="before")

    p = sub.add_parser("undo", help="undo own latest/specified operation")
    p.add_argument("--root", required=True)
    p.add_argument("--op")
    p.add_argument("--mixed", help="museum internal mixed op id; applies delivery policy")

    p = sub.add_parser("redo", help="redo own undone operation")
    p.add_argument("--root", required=True)

    p = sub.add_parser(
        "withdraw-delivered",
        help="coop branch appends a public withdrawal of a delivered change",
    )
    p.add_argument("--root", required=True)
    p.add_argument("--op", required=True)

    p = sub.add_parser("push", help="write a sanitized public packet")
    p.add_argument("--root", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--peer")

    p = sub.add_parser("merge", help="three-way merge a public packet")
    p.add_argument("--root", required=True)
    p.add_argument("--packet", required=True)
    p.add_argument("--answer-out")

    p = sub.add_parser("ack", help="acknowledge a merge answer and confirm common base")
    p.add_argument("--root", required=True)
    p.add_argument("--answer", required=True)

    p = sub.add_parser("resolve", help="resolve a public conflict sheet")
    p.add_argument("--root", required=True)
    p.add_argument("--conflict", required=True)
    p.add_argument("--choice", choices=["ours", "theirs", "text"], required=True)
    p.add_argument("--text")

    p = sub.add_parser("audit", help="scan counterpart-readable files for private markers")
    p.add_argument("--external", action="append", required=True)
    p.add_argument("--canary", action="append", default=[])

    p = sub.add_parser("demo", help="run the built-in end-to-end scenario")
    p.add_argument("--root", default="demo-run")

    _build_errata_parser(sub)

    return parser


def _build_errata_parser(sub) -> None:
    """Errata / completion-certificate subcommands."""
    p = sub.add_parser("errata-init", help="create an errata case")
    p.add_argument("--root", required=True)
    p.add_argument("--case-id", required=True)
    p.add_argument("--source-hall", required=True)
    p.add_argument(
        "--anchor",
        action="append",
        required=True,
        help="ANCHOR=OLD=>NEW, e.g. A1=潮水退回桥下。=>潮水漫过桥下。",
    )

    p = sub.add_parser("errata-hall", help="register a hall and its public name")
    p.add_argument("--root", required=True)
    p.add_argument("--hall", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--no-claim", action="store_true", help="hall does not claim the new sentence")

    p = sub.add_parser("errata-round", help="open a screening round")
    p.add_argument("--root", required=True)
    p.add_argument("--identity", required=True, help="screening identity")
    p.add_argument("--deadline")
    p.add_argument("--sampling-end")

    p = sub.add_parser("errata-submission", help="record an original/revised submission")
    p.add_argument("--root", required=True)
    p.add_argument("--hall", required=True)
    p.add_argument("--round")
    p.add_argument("--kind", choices=["original", "revised"], required=True)
    p.add_argument("--segment", action="append", required=True, help="ANCHOR=TEXT")
    p.add_argument("--handed-at", required=True)
    p.add_argument("--accepted-at")
    p.add_argument("--identity", help="screening identity stamped on the material")

    p = sub.add_parser("errata-notice", help="record receipt of the notice (not a fix)")
    p.add_argument("--root", required=True)
    p.add_argument("--hall", required=True)
    p.add_argument("--received-at", required=True)
    p.add_argument("--anchor", action="append")

    p = sub.add_parser("errata-segment", help="record arrival of a replacement segment")
    p.add_argument("--root", required=True)
    p.add_argument("--hall", required=True)
    p.add_argument("--round")
    p.add_argument("--anchor", required=True)
    p.add_argument("--text", required=True)
    p.add_argument("--received-at", required=True)
    p.add_argument("--identity")

    p = sub.add_parser("errata-sample", help="record an on-screen sample")
    p.add_argument("--root", required=True)
    p.add_argument("--hall", required=True)
    p.add_argument("--round")
    p.add_argument("--anchor", required=True)
    p.add_argument("--observed", required=True)
    p.add_argument("--sampled-at", required=True)
    p.add_argument("--authentic", action="store_true")
    p.add_argument("--identity")
    p.add_argument("--forwarded", action="store_true")
    p.add_argument("--old-present", action="store_true")
    p.add_argument("--digest", help="opaque screenshot digest, for duplicate detection")
    p.add_argument("--image-ref", help="private-only image reference")

    p = sub.add_parser("errata-board", help="print the public board")
    p.add_argument("--root", required=True)
    p.add_argument("--round")

    p = sub.add_parser("errata-evaluate", help="print full evaluation")
    p.add_argument("--root", required=True)
    p.add_argument("--hall")
    p.add_argument("--round")

    p = sub.add_parser("errata-notice-sheet", help="build the public errata notice")
    p.add_argument("--root", required=True)
    p.add_argument("--hall", required=True)
    p.add_argument("--round")

    p = sub.add_parser("errata-certify", help="issue a formal completion certificate")
    p.add_argument("--root", required=True)
    p.add_argument("--hall", required=True)
    p.add_argument("--round")
    p.add_argument("--issued-at")

    p = sub.add_parser("errata-closeout", help="batch closeout for a round")
    p.add_argument("--root", required=True)
    p.add_argument("--round")

    p = sub.add_parser("errata-hold", help="hold or release a hall for review")
    p.add_argument("--root", required=True)
    p.add_argument("--hall", required=True)
    p.add_argument("--reason")
    p.add_argument("--release", action="store_true")

    p = sub.add_parser("errata-verify", help="re-verify an issued certificate")
    p.add_argument("--root", required=True)
    p.add_argument("--certificate", required=True)

    p = sub.add_parser("errata-receipt", help="write the public case receipt")
    p.add_argument("--root", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("errata-private", help="store private draft / responsible person")
    p.add_argument("--root", required=True)
    p.add_argument("--hall", required=True)
    p.add_argument("--anchor")
    p.add_argument("--draft")
    p.add_argument("--responsible")


def _errata_anchors(values: Sequence[str]):
    anchors = []
    for value in values:
        if "=" not in value or "=>" not in value:
            raise argparse.ArgumentTypeError(
                "errata anchor must be ANCHOR=OLD=>NEW"
            )
        anchor_id, rest = value.split("=", 1)
        old, new = rest.split("=>", 1)
        anchors.append((anchor_id, old, new))
    return anchors


def _errata_segments(values: Sequence[str]) -> Dict[str, str]:
    segments: Dict[str, str] = {}
    for value in values:
        if "=" not in value:
            raise argparse.ArgumentTypeError("segment must be ANCHOR=TEXT")
        anchor_id, text = value.split("=", 1)
        segments[anchor_id] = text
    return segments


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "init":
        ws = Workspace.init(
            args.root,
            role=args.role,
            author=args.author,
            anchors=_anchors_from_args(args.anchor),
            force=args.force,
        )
        _print_json({"status": "initialized", "root": str(ws.root), "role": ws.role})
        return 0

    if args.command == "demo":
        from .demo import run_demo

        report = run_demo(Path(args.root))
        _print_json(report)
        return 0 if report.get("ok") else 1

    if args.command == "audit":
        findings = scan_for_leaks(args.external, args.canary)
        _print_json({"clean": not findings, "findings": findings})
        return 0 if not findings else 4

    if args.command.startswith("errata-"):
        return _run_errata(args)

    if args.command == "deliver":
        source = Workspace(args.source)
        result = source.deliver_to(args.to, exchange_packet=args.packet)
        _print_json(
            {
                "status": "delivered",
                "to": args.to,
                "packet": result["packet"]["packet_id"] if result["packet"] else None,
                "policy": result["policy"],
            }
        )
        return 0

    ws = Workspace(args.root)

    if args.command == "text":
        sys.stdout.write(ws.public_text())
        return 0

    if args.command == "edit":
        kwargs = dict(
            start=args.start,
            end=args.end,
            old=args.old,
            occurrence=args.occurrence,
        )
        if args.mixed_note:
            result = ws.mixed_edit(
                args.anchor,
                args.text,
                args.mixed_note,
                placement=args.note_placement,
                note_id=args.note_id,
                **kwargs,
            )
            _print_json(result)
        else:
            op = ws.edit(args.anchor, args.text, **kwargs)
            _print_json(op)
        return 0

    if args.command == "note":
        note = ws.add_private_note(args.anchor, args.text, args.placement)
        _print_json(note)
        return 0

    if args.command == "undo":
        if args.mixed:
            result = ws.undo_mixed(args.mixed)
            _print_json(result)
            return 0
        op = ws.undo(args.op)
        _print_json(op)
        return 0

    if args.command == "redo":
        _print_json(ws.redo())
        return 0

    if args.command == "withdraw-delivered":
        _print_json(ws.withdraw_delivered(args.op))
        return 0

    if args.command == "push":
        packet = ws.push(args.out, peer=args.peer)
        _print_json(
            {"status": "pushed", "packet_id": packet["packet_id"], "out": args.out}
        )
        return 0

    if args.command == "merge":
        report = ws.merge_packet(args.packet, answer_out=args.answer_out)
        _print_json(report)
        return 3 if report.get("status") == "conflict" else 0

    if args.command == "ack":
        _print_json(ws.acknowledge_answer(args.answer))
        return 0

    if args.command == "resolve":
        op = ws.resolve_conflict(args.conflict, args.choice, text=args.text)
        _print_json(op)
        return 0

    parser.error(f"unhandled command {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
