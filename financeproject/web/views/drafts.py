"""Statements an AI assistant read: what the checks found, the lines to compare, the import (``ingest.drafts``).

A draft is reviewed on the page of an import's preview. It stays until it is imported or discarded. A statement the
assistant hands in again has a new number, so the page of the earlier reading can no longer import anything.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from financeproject import config
from financeproject.errors import FinanceError
from financeproject.ingest import drafts
from financeproject.ingest.drafts import (
    BAD,
    FIGURES,
    GOOD,
    LOOK,
    NOTE,
    REMARKS,
    Draft,
    Remark,
)
from financeproject.ingest.importer import ImportResult, has_postings
from financeproject.ingest.pdfcheck import AMOUNT, BALANCE, DATE
from financeproject.ledger.accounts import find_account
from financeproject.ledger.db import auto_backup
from financeproject.web.app import flash, ledger_session, money, redirect, render
from financeproject.web.forms import choices
from financeproject.web.i18n import translator
from financeproject.web.views import imports

router = APIRouter()

MARKS = {AMOUNT: "check the amount", DATE: "check the date", BALANCE: "check the balance"}
TEXTS = (*(text for _, text in REMARKS.values()), *FIGURES.values(), *MARKS.values())
"""Texts of the core that this page translates."""


def _draft(request: Request, number: int) -> Draft:
    try:
        return drafts.get(request.app.state.ledger.path, number)
    except FinanceError as exc:
        _ = translator(config.language())
        gone = _("There is no draft {n}: it was imported or discarded, or your assistant has read the statement again (then it has a new number).", n=number)
        raise HTTPException(status_code=404, detail=gone) from exc


def remark_text(remark: Remark, _) -> str:
    """A remark in the interface's language and number format."""
    args = {k: money(v) if isinstance(v, Decimal) else v for k, v in remark.args.items() if k != "rows"}
    if "name" in args:
        args["name"] = _(args["name"])
    return _(remark.text, **args)


def _options(data) -> dict[str, str]:
    """How to import a draft, as strings (they travel from the preview to the import)."""
    return {
        "payments_from": str(data.get("payments_from") or ""),
        "opening": "1" if data.get("opening") == "1" else "",
        "learn": "0" if data.get("learn") == "0" else "1",
    }


def _run(s, draft: Draft, options: dict[str, str], *, dry_run: bool, overrides: dict[int, str] | None = None):
    return drafts.import_draft(
        s, draft, dry_run=dry_run, add_opening=options["opening"] == "1", use_model=options["learn"] != "0",
        payments_from=options["payments_from"] or None, overrides=overrides,
    )


@router.get("/import/drafts/{number}")
def review(request: Request, number: int):
    draft = _draft(request, number)
    # an unticked box sends nothing: the hidden field before it says 0, and the last of the two counts
    options = _options(dict(request.query_params))
    _ = translator(config.language())
    with ledger_session(request) as s:
        try:
            result = _run(s, draft, options, dry_run=True)
            new_account = not has_postings(s, find_account(s, draft.account))
        except FinanceError as exc:  # its account was closed or deleted since, for example: it can still be discarded
            result, new_account = ImportResult(Path(draft.file_name), "", errors=[str(exc)]), False
        s.rollback()
        choices_ = choices(s)
    found = {level: [] for level in (BAD, LOOK, GOOD, NOTE)}
    for remark in drafts.remarks(draft):
        found[remark.level].append((remark_text(remark, _), remark.rows))
    return render(
        request, "import_preview.html", section="import", result=result, statement=draft.statement(), upload_id="",
        file_name=draft.file_name, options=options, choices=choices_, editable=imports.editable,
        how=lambda row: imports.how_label(row, _), draft=draft, remarks=found, new_account=new_account,
        marks={line: [_(MARKS[x]) for x in what] for line, what in drafts.flags(draft).items()},
    )


@router.post("/import/drafts/{number}/check")
async def check(request: Request, number: int):
    """Look the draft up in the PDF's own text; the file is not kept."""
    draft = _draft(request, number)
    form = await request.form()
    upload = form.get("file")
    _ = translator(config.language())
    if upload is None or isinstance(upload, str) or not upload.filename:
        flash(request, "error", _("Choose a file."))
        return redirect(f"/import/drafts/{number}")
    upload_id, path = await imports.save_upload(upload)
    try:
        drafts.update(drafts.look_in_pdf(draft, path))
    except FinanceError as exc:
        flash(request, "error", str(exc))
    finally:
        imports.discard_upload(upload_id)
    return redirect(f"/import/drafts/{number}")


@router.post("/import/drafts/{number}")
async def confirm(request: Request, number: int):
    draft = _draft(request, number)
    data = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    path = request.app.state.ledger.path
    auto_backup(path, config.backup_dir())
    with ledger_session(request) as s:
        result = _run(s, draft, _options(data), dry_run=False, overrides=imports.chosen(data))
        if result.errors:
            s.rollback()
    if not result.errors:
        drafts.remove(draft)
    return render(request, "import_result.html", section="import", result=result, file_name=draft.file_name)


@router.post("/import/drafts/{number}/discard")
def discard(request: Request, number: int):
    draft = _draft(request, number)
    drafts.discard(request.app.state.ledger.path, number)
    _ = translator(config.language())
    flash(request, "ok", _("The draft of {file} was discarded.", file=draft.file_name))
    return redirect("/import")
