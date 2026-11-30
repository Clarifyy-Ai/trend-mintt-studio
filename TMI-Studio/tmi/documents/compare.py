"""Compare two documents: unified text diff + similarity, and cell-level table diff."""

from __future__ import annotations

import difflib

MAX_DIFF_LINES = 400
MAX_CELL_CHANGES = 300


def text_diff(a: str, b: str, name_a: str = "a", name_b: str = "b") -> dict:
    la, lb = (a or "").splitlines(), (b or "").splitlines()
    diff = list(difflib.unified_diff(la, lb, fromfile=name_a, tofile=name_b, lineterm="", n=2))
    matcher = difflib.SequenceMatcher(None, la, lb, autojunk=False)
    added = sum(1 for d in diff if d.startswith("+") and not d.startswith("+++"))
    removed = sum(1 for d in diff if d.startswith("-") and not d.startswith("---"))
    return {"identical": la == lb, "similarity": round(matcher.ratio(), 4), "lines_added": added,
            "lines_removed": removed, "diff": diff[:MAX_DIFF_LINES], "diff_truncated": len(diff) > MAX_DIFF_LINES}


def table_diff(rows_a: list[list[str]], rows_b: list[list[str]], key_column: int | None = None) -> dict:
    """Cell diff by position, or by a key column when given (detects added/removed rows)."""
    out = {"rows_a": len(rows_a), "rows_b": len(rows_b),
           "cols_a": max((len(r) for r in rows_a), default=0), "cols_b": max((len(r) for r in rows_b), default=0)}
    changes, added, removed = [], [], []
    if key_column is not None:
        def index(rows):
            return {(r[key_column] if key_column < len(r) else ""): (i, r) for i, r in enumerate(rows)}
        ia, ib = index(rows_a), index(rows_b)
        removed = [k for k in ia if k not in ib]
        added = [k for k in ib if k not in ia]
        for k in ia:
            if k in ib:
                ra, rb = ia[k][1], ib[k][1]
                for c in range(max(len(ra), len(rb))):
                    va, vb = (ra[c] if c < len(ra) else ""), (rb[c] if c < len(rb) else "")
                    if va != vb:
                        changes.append({"key": k, "col": c, "a": va, "b": vb})
    else:
        for r in range(max(len(rows_a), len(rows_b))):
            ra = rows_a[r] if r < len(rows_a) else None
            rb = rows_b[r] if r < len(rows_b) else None
            if ra is None:
                added.append(r)
                continue
            if rb is None:
                removed.append(r)
                continue
            for c in range(max(len(ra), len(rb))):
                va, vb = (ra[c] if c < len(ra) else ""), (rb[c] if c < len(rb) else "")
                if va != vb:
                    changes.append({"row": r, "col": c, "a": va, "b": vb})
    out.update(identical=not changes and not added and not removed, cell_changes=changes[:MAX_CELL_CHANGES],
               cell_change_count=len(changes), rows_added=added[:200], rows_removed=removed[:200])
    return out


def compare_results(a: dict, b: dict, key_column: int | None = None) -> dict:
    tables_a, tables_b = a.get("tables") or [], b.get("tables") or []
    tables = [{"index": i, "source_a": tables_a[i].get("source"), "source_b": tables_b[i].get("source"),
               **table_diff(tables_a[i]["rows"], tables_b[i]["rows"], key_column)}
              for i in range(min(len(tables_a), len(tables_b)))]
    return {"a": a.get("name"), "b": b.get("name"), "kind_a": a.get("kind"), "kind_b": b.get("kind"),
            "same_bytes": a.get("sha256") == b.get("sha256"),
            "text": text_diff(a.get("text") or "", b.get("text") or "", a.get("name") or "a", b.get("name") or "b"),
            "table_count_a": len(tables_a), "table_count_b": len(tables_b), "tables": tables}
