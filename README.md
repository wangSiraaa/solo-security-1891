# 本地协作字幕编辑器

一套无第三方依赖的本地双目录协作编辑器。馆内目录同时保存公开台词与私有旁注；合作社目录和交换包只包含经过白名单导出的公开数据。

## 选定的撤销权方案

采用题目中的第二种方案：

> **交付时给合作社分出一条自主的公开编辑史。**

具体权限是：

- 合作社端可以在断线时编辑、`undo`、`redo` **本人的公开操作**，这些操作有独立的 `PUB-C-####` 编号。
- 已交付公开分支的撤回权归合作社分支：它可用 `withdraw-delivered` 追加一笔新的合作社公开撤回；历史不会被馆内远程抹掉。
- 馆内对**尚未交付**的混合笔可以整笔撤销，公开字句和私有旁注在一次本地裁定中一起回退。
- 混合笔的公开半笔一旦交付并确认，馆内不能再把整笔事务从共同历史中抹除。馆内撤混合笔时：
  - 私有半笔在馆内撤销；
  - 同时生成一笔**新的、独立编号的公开订正提案**；
  - 该提案回到合作社端，按最后确认的共同公开底稿做三方合并。
- 合并始终只看公开锚点和公开字符区间，不读取、不导出私有旁注或其全文偏移。

这保留了合作社离线撤销/重做的确定性；代价是馆内已交付混合笔不再有跨边界的原子整笔撤销，只能做公开订正。

## 勘误与完成证（`collab_editor/errata.py`）

除了上面“谁改了公开字句”的协作问题，本项目还处理“哪家馆真的把新句放上了银幕、何时”的整改问题。二者用同一套公开/私有边界，但状态机独立。

### 分清的四件事

1. **原稿与改稿来件**：每次 `record_submission` 追加一条，保留每段实际文字与交稿、签收时间；追加式，旧来件永不被覆盖。
2. **勘误通知**：`record_notice_receipt` 只表示收到通知，**绝不**让公开栏显示“已修”。
3. **合规替段到站**：`record_segment_receipt` 单独记录，到站时间才是“已修”的判定基准。
4. **上屏截屏**：`record_sample` 记录采样时间、真实性确认、场次身份、是否旧句仍在、是否转达，以及一个不透明摘要 `digest`（用于识别一图冒充两馆）。

### 发证条件

只有在一个**特定锚点**上同时满足以下全部条件，才发正式完成证：

- 改稿来件含新句，且其场次身份 = 本轮场次身份（同名另一场不算）；
- 替段已签收，文字合规，到站不晚于补正期限与采样结束；
- 有一份**真实**、**本场**、**非转达**的截屏，采样时间 ≥ 替段到站时间且 ≤ 采样结束，画面为新句、旧句不在；
- 该截屏摘要未被另一家馆（或另一场）先占用（先记录者拥有，后者列为待核 `截屏重复待核`）。

`build_errata_notice` 生成一页只涉及特定锚点的勘误通知，且要求**原稿与改稿来件都齐全**才成文，写明原哪里写错、改稿何时签收。

### 两种发证模式（题目允许二者之一）

- **单馆即签**：`certify_hall`，一家证据齐备就单独发证。先完成者先拿证，不必等别的馆。
- **统一结案**：`closeout_round`，录取名单式列出本轮所有已合格馆并统一签一页清单；未齐者列入 `pending` 待核，不入证，也不拖慢已合格馆。

两模式共用同一冻结的证书实体（`certificate_hash` + `certificate_ledger.json`）。同一馆同一轮重复发证返回原证，不重写历史。

### 两轮故事的可审性

`verify_certificate` 会重算证书正文哈希，并逐项对照追加式记录（提交版本、替段到站时间、截屏摘要/文字/采样时间）。因此第一轮已发的旧证在任何时候都能复核出仍是**当时那一轮的证据**，不会被换成第二轮的今天字。第二轮里，同名另一场（`segment_other_screening`）或旧句仍在（`old_sentence_still_present`）的馆只会被拒绝，已合规的馆照常获证。

### 暂存与隐私

- 证据确有模糊时用 `hold_for_review` 暂存该馆，公开栏显示 `暂存待核`，不发证；`release_hold` 解除。
- 纠错私稿（`set_private_draft`）、负责人姓名（`set_responsible_person`）与截屏图片引用只进 `private/private.json`（0700/0600）。公开回单 `public_case_receipt` 只含馆名（`public_halls` 白名单）、期限、证书摘要与操作史，不含私稿、姓名或图片路径。

CLI 子命令（`errata-init`、`errata-hall`、`errata-round`、`errata-submission`、`errata-notice`、`errata-segment`、`errata-sample`、`errata-board`、`errata-evaluate`、`errata-notice-sheet`、`errata-certify`、`errata-closeout`、`errata-hold`、`errata-verify`、`errata-receipt`、`errata-private`）见 `examples/errata_scenario.sh`。该脚本用独立进程跑完“两馆齐件→单馆先证→一馆同名另一场只许另一馆最终获证→旧证仍可复核”的完整流程。

## 一键验证

```bash
bash ./demo.sh
```

它会运行：

1. 37 个单元测试（含 26 个勘误发证测试）；
2. 47 项内置端到端断言，生成在 `demo-run/`；
3. 独立进程的协作 CLI 场景，生成在 `cli-run/`；
4. 独立进程的勘误发证 CLI 场景，生成在 `errata-cli-run/`。

只运行内置场景：

```bash
python3 -m collab_editor demo --root ./demo-run
cat ./demo-run/DEMO-REPORT.md
```

只运行两条同文句的真实 CLI 流程：

```bash
bash examples/scenario.sh ./cli-run
```

只运行勘误发证流程：

```bash
bash examples/errata_scenario.sh ./errata-cli-run
cat ./errata-cli-run/public-receipt.json
```

## 目录与信任边界

```text
museum/
  collab.json
  doc.json                 # 公开锚点和公开文本
  history.json             # 公开史
  public.txt               # 可发出的公开稿
  outbox/                  # 白名单公开包
  reports/                 # 公开合并答复
  conflicts/               # 公开冲突单
  private/                 # 0700
    private.json           # 旁注、全文位置、内部 MX/PV 序号和混合事务映射

coop/
  collab.json
  doc.json
  history.json             # 交付后自主的公开史
  stacks.json              # 本人 undo/redo 栈，只含公开 span
  undo-policy.json
  outbox/ reports/ conflicts/

exchange/
  *.json                   # 双方实际交换的公开包/答复
```

勘误案目录（`errata.py`）单独于协作目录，但同样分包：

```text
case/
  case.json                # 公开：馆名、期限、提交/通知/替段/采样、证书
  certificate_ledger.json  # 公开：已发证书的冻结哈希
  certificates/            # 公开：每张完成证 CERT-####.json
  closeouts/               # 公开：统一结案单 BATCH-####.json
  receipts/                # 公开：回单
  exchange/                # 公开：可交换回单
  private/                 # 0700
    private.json           # 0600：纠错私稿、负责人姓名、截屏图片引用、私有日志
```


真正不能给对方读的是 `museum/private/`。合作社目录、`exchange/`、馆内 `outbox/`、公开报告和冲突单都可接受隐私扫描：

```bash
python3 -m collab_editor audit \
  --external ./cli-run/coop \
  --external ./cli-run/exchange \
  --external ./cli-run/museum/outbox \
  --canary '你的私有旁注特征串'
```

## 两条同文句的操作方式

初始化时给两句相同文字分配不同的稳定公开锚点，例如 `A1`、`A2`。因此“改第二句”不会因为字符串相同而误中第一句；私有旁注挂在 `A1` 上，也不会用会漂移的绝对全文偏移去改写公开稿。

```bash
./collab init --root /tmp/page/museum --role museum --author museum \
  --anchor 'A1=潮水退回桥下。' \
  --anchor 'A2=潮水退回桥下。'

./collab deliver --from /tmp/page/museum --to /tmp/page/coop \
  --packet /tmp/exchange/delivery.json

./collab edit --root /tmp/page/coop --anchor A2 \
  --old '潮水退回桥下。' --text '潮水漫过桥下。'
./collab undo --root /tmp/page/coop
./collab redo --root /tmp/page/coop
./collab push --root /tmp/page/coop --out /tmp/exchange/coop.json

./collab note --root /tmp/page/museum --anchor A1 \
  --text '私有双关考证，不能出门'
./collab merge --root /tmp/page/museum \
  --packet /tmp/exchange/coop.json \
  --answer-out /tmp/exchange/answer.json
```

合并答复中的 `affected_locations` 只包含公开锚点和锚点内字符位置，例如：

```json
{
  "anchor": "A2",
  "base_start": 2,
  "base_end": 4,
  "before": "退回",
  "after": "漫过"
}
```

随后馆内可在旁注所属的同一公开锚点 `A1` 改一个字：

```bash
./collab edit --root /tmp/page/museum --anchor A1 \
  --old '潮水退回桥下。' --text '潮光退回桥下。'
./collab push --root /tmp/page/museum --peer coop \
  --out /tmp/exchange/museum.json
./collab merge --root /tmp/page/coop --packet /tmp/exchange/museum.json
```

该答复只会指出 `A1` 的一处公开 hunk；私有注不会变成第二个位置，也不会制造公共冲突。

## 同一行被双方各自切开

初始公开锚点 `L1 = 一二三四五六七八`，双方离线分别在第 2、5 个字符处插入换行：

```text
共同底稿：一二三四五六七八
馆内切点：一二 / 三四五六七八
合作切点：一二三四五 / 六七八
合并结果：一二
          三四五
          六七八
```

合并器以最后确认的共同公开底稿为 base 做三方 span 合并。不同偏移的切点会同时保留；完全相同的切点和相同插入会幂等合并；同一点插入不同文本或重叠替换会生成一张公开冲突单，指出唯一的锚点和字符区间。

冲突单位于 `conflicts/CF-####.json` 和 `.txt`，可选择：

```bash
./collab resolve --root <workspace> --conflict CF-0001 --choice ours
./collab resolve --root <workspace> --conflict CF-0001 --choice theirs
```

## 混合修改

```python
from collab_editor import Workspace

museum = Workspace("./museum")
result = museum.mixed_edit(
    "A1",
    "新的公开句子",
    "新的私有旁注或对原旁注的修订",
    old="旧的公开句子",
    note_id="NT-0001",       # 可选：修订既有旁注
)

# 未交付：整笔撤销。
museum.undo_mixed(result["internal_id"])
```

若公开半笔已经交付并确认，再次调用 `undo_mixed` 会返回：

```json
{
  "policy": "public-correction-proposed",
  "public_correction": {
    "kind": "correction",
    "corrects": "PUB-M-0001"
  }
}
```

外部包经过 `privacy.public_op_view()` 白名单构造，不会复制内部对象，因此不会带出：

- `MX-####` / `PV-####` 内部编号；
- 旁注正文或 `annotations` 字段；
- `full_text_start` / `full_text_end`；
- `internal_seq`、纯私有操作次数或私有计数；
- 馆内混合事务到公开操作的映射。

公开编号只数公开变化；纯私有注不占用、不断开公开编号。

## 主要模块

- `collab_editor/document.py`：稳定锚点公开文档和 span 编辑。
- `collab_editor/merge.py`：只依赖公开 base/local/remote 的三方合并。
- `collab_editor/workspace.py`：目录存储、undo/redo、交付、包、确认、冲突和混合事务策略。
- `collab_editor/privacy.py`：白名单导出与泄漏扫描。
- `collab_editor/errata.py`：勘误通知、替段到站、上屏采样、发证、统一结案与证书复核。
- `collab_editor/demo.py`：题目场景的可执行断言。
- `tests/test_collab_editor.py`：协作编辑器回归测试。
- `tests/test_errata.py`：勘误发证回归测试。

## 非目标

这是本地文件协作原型，不提供实时 CRDT 协同、服务端鉴权或恶意同机用户隔离。若要把目录边界变成操作系统级保密边界，应以另一个低权限用户运行合作社端，只通过权限受限的 `exchange/` 交换包，并且不要共享整个馆内目录。
