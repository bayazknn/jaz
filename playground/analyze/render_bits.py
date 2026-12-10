"""Shared HTML bits for report pages: a status banner and an answer table that never shows 'Empty DataFrame'."""

from html import escape

LABELS = {"partial": "Partial answer", "no_data": "No data for this question", "not_answerable": "Cannot be answered from this data"}
CSS = (".status{border-left:5px solid #d97706;background:#fff7ed;padding:8px 12px;margin:6px 0;font-size:14px}"
       ".status b{color:#92400e}.status .next{margin-top:4px}")


def status_banner(rep) -> str:
    status = getattr(rep, "answer_status", "answered") or "answered"
    if status == "answered":
        return ""
    nxt = getattr(rep, "next_step", "") or ""
    return (f"<div class=status><b>⚠️ {escape(LABELS.get(status, status))}</b>"
            + (f"<div class=next>➡️ <b>Next step:</b> {escape(nxt)}</div>" if nxt else "") + "</div>")


def answer_html(rep, n: int = 15) -> str:
    t = rep.answer_table
    if len(t) == 0:
        return "<p><i>No answer rows (see the status above).</i></p>" if status_banner(rep) else "<p><i>No answer rows.</i></p>"
    return t.head(n).to_html(index=False)
