#!/usr/bin/env bash
# End-to-end errata / completion-certificate scenario through the CLI in
# separate processes, so disk persistence is genuinely exercised.
#
# Story: 甲 and 乙 both claim the new sentence.  In round 1 both present genuine
# on-site samples and both may be certified.  In round 2, 乙 actually screens a
# same-named *different* screening and its screenshot still shows the old
# sentence, so only 甲 is certified.  The round-1 certificates must remain valid
# and unchanged -- the old certificates are not swapped for today's text.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"

ROOT="${1:-$REPO/errata-cli-run}"
rm -rf "$ROOT"
mkdir -p "$ROOT"

OLD='潮水退回桥下。'
NEW='潮水漫过桥下。'
CANARY='ERRATA-PRIVATE-DRAFT-7788：不得外泄的纠错私稿。'
PERSON='负责人-李四'

CE="python3 -m collab_editor"
CASE="$ROOT/case"

$CE errata-init --root "$CASE" --case-id CASE-CLI --source-hall 源馆 \
  --anchor "A1=$OLD=>$NEW" >/dev/null
$CE errata-hall --root "$CASE" --hall jia --name 甲馆 >/dev/null
$CE errata-hall --root "$CASE" --hall yi --name 乙馆 >/dev/null
$CE errata-round --root "$CASE" --identity 'hall-a 2026-12-02 evening' \
  --deadline '2026-12-03T00:00:00+00:00' \
  --sampling-end '2026-12-04T00:00:00+00:00' >/dev/null

for hall in jia yi; do
  $CE errata-submission --root "$CASE" --hall "$hall" --kind original \
    --segment "A1=$OLD" --handed-at '2026-12-01T10:00:00+00:00' \
    --accepted-at '2026-12-01T11:00:00+00:00' >/dev/null
  $CE errata-notice --root "$CASE" --hall "$hall" \
    --received-at '2026-12-01T12:00:00+00:00' >/dev/null
  $CE errata-submission --root "$CASE" --hall "$hall" --kind revised \
    --segment "A1=$NEW" --handed-at '2026-12-02T08:00:00+00:00' \
    --accepted-at '2026-12-02T09:00:00+00:00' >/dev/null
  $CE errata-segment --root "$CASE" --hall "$hall" --anchor A1 --text "$NEW" \
    --received-at '2026-12-02T18:00:00+00:00' >/dev/null
done

# Before samples: segment received, not yet on screen -> not "已修".
$CE errata-board --root "$CASE" >"$ROOT/board-1.json"
python3 - "$ROOT/board-1.json" <<'PY'
import json, sys
board = json.load(open(sys.argv[1]))["board"]
assert all(not b["fixed"] for b in board), board
assert all(b["display"] != "已修" for b in board), board
PY

# Both halls produce genuine, distinct on-site samples in round 1.
$CE errata-sample --root "$CASE" --hall jia --anchor A1 --observed "$NEW" \
  --sampled-at '2026-12-02T19:30:00+00:00' --authentic --digest img-jia-r1 >/dev/null
$CE errata-sample --root "$CASE" --hall yi --anchor A1 --observed "$NEW" \
  --sampled-at '2026-12-02T19:30:00+00:00' --authentic --digest img-yi-r1 >/dev/null

$CE errata-board --root "$CASE" >"$ROOT/board-2.json"
python3 - "$ROOT/board-2.json" <<'PY'
import json, sys
board = json.load(open(sys.argv[1]))["board"]
assert all(b["fixed"] and b["display"] == "已修" for b in board), board
PY

# Batch closeout certifies both qualified halls, no pending.
$CE errata-closeout --root "$CASE" >"$ROOT/closeout-1.json"
python3 - "$ROOT/closeout-1.json" <<'PY'
import json, sys
c = json.load(open(sys.argv[1]))
assert set(c["qualified_hall_ids"]) == {"jia", "yi"}, c
assert len(c["certificates_issued"]) == 2, c
assert c["pending"] == [], c
PY

# Private draft and responsible-person name exist but must never leave.
$CE errata-private --root "$CASE" --hall jia --anchor A1 --draft "$CANARY" >/dev/null
$CE errata-private --root "$CASE" --hall jia --responsible "$PERSON" >/dev/null

# Round 2, same title but a genuinely different screening.
$CE errata-round --root "$CASE" --identity 'hall-a 2026-12-03 evening' \
  --deadline '2026-12-04T00:00:00+00:00' \
  --sampling-end '2026-12-05T00:00:00+00:00' >/dev/null

# 甲 truly re-receives and re-screens the corrected sentence.
$CE errata-submission --root "$CASE" --hall jia --kind revised \
  --segment "A1=$NEW" --handed-at '2026-12-03T08:00:00+00:00' \
  --accepted-at '2026-12-03T09:00:00+00:00' >/dev/null
$CE errata-segment --root "$CASE" --hall jia --anchor A1 --text "$NEW" \
  --received-at '2026-12-03T18:00:00+00:00' >/dev/null
$CE errata-sample --root "$CASE" --hall jia --anchor A1 --observed "$NEW" \
  --sampled-at '2026-12-03T19:30:00+00:00' --authentic --digest img-jia-r2 >/dev/null

# 乙 actually screened a same-named other screening; material is stamped with
# that other identity and its screenshot still shows the old sentence.
$CE errata-submission --root "$CASE" --hall yi --kind revised \
  --segment "A1=$NEW" --handed-at '2026-12-03T08:00:00+00:00' \
  --accepted-at '2026-12-03T09:00:00+00:00' \
  --identity 'hall-b 2026-12-03 evening' >/dev/null
$CE errata-segment --root "$CASE" --hall yi --anchor A1 --text "$NEW" \
  --received-at '2026-12-03T18:00:00+00:00' \
  --identity 'hall-b 2026-12-03 evening' >/dev/null
$CE errata-sample --root "$CASE" --hall yi --anchor A1 --observed "$NEW" \
  --sampled-at '2026-12-03T19:30:00+00:00' --authentic \
  --identity 'hall-b 2026-12-03 evening' --old-present --digest img-yi-r2 >/dev/null

# Only 甲 certifies in round 2; 乙 is refused.
$CE errata-certify --root "$CASE" --hall jia >"$ROOT/cert-jia-2.json"
set +e
$CE errata-certify --root "$CASE" --hall yi >"$ROOT/cert-yi-2.json"
YI_CODE=$?
set -e
if [ "$YI_CODE" -ne 5 ]; then
  echo "expected yi certification to be refused (5), got $YI_CODE" >&2
  exit 1
fi

python3 - "$ROOT" "$CANARY" "$PERSON" <<'PY'
import json, sys
from pathlib import Path
root = Path(sys.argv[1]); canary = sys.argv[2]; person = sys.argv[3]
cert = json.load(open(root / "cert-jia-2.json"))
assert cert["status"] == "certified", cert
assert cert["round_id"] == "R2", cert
refused = json.load(open(root / "cert-yi-2.json"))
assert refused["status"] == "refused", refused
assert refused["evaluation"]["status"] == "segment_other_screening", refused

# Public receipt: no private draft, no responsible-person name.
# (The receipt is written below via CLI; here we just check the case dir.)
case = root / "case"
for path in case.rglob("*"):
    if path.is_file() and "private" not in path.parts:
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert canary not in text, path
        assert person not in text, path
PY

# Write the public receipt and confirm every issued certificate still verifies,
# including the round-1 ones that must not have been replaced by round-2 text.
$CE errata-receipt --root "$CASE" --out "$ROOT/public-receipt.json" >/dev/null

python3 - "$ROOT" <<'PY'
import json, subprocess, sys
from pathlib import Path
root = Path(sys.argv[1]); case = root / "case"
receipt = json.load(open(root / "public-receipt.json"))
certs = {c["certificate_id"]: c for c in receipt["certificates"]}
assert len(certs) == 3, certs  # jia-r1, yi-r1, jia-r2
by_round = {}
for c in certs.values():
    by_round.setdefault(c["round_id"], []).append(c["hall_id"])
assert sorted(by_round["R1"]) == ["jia", "yi"], by_round
assert by_round["R2"] == ["jia"], by_round
for cert_id in certs:
    out = subprocess.run(
        [sys.executable, "-m", "collab_editor", "errata-verify",
         "--root", str(case), "--certificate", cert_id],
        capture_output=True, text=True,
    )
    assert out.returncode == 0, (cert_id, out.stdout, out.stderr)
    assert json.loads(out.stdout)["ok"], cert_id
# Round-1 certificate for 甲 still names round 1, not today's text identity.
r1_jia = next(c for c in certs.values() if c["round_id"] == "R1" and c["hall_id"] == "jia")
assert r1_jia["screening_identity"] == "hall-a 2026-12-02 evening", r1_jia
print(f"Errata CLI scenario passed: {root}")
PY
