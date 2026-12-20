"""spec_data.py → youngb0_spec.xlsx (교수님 템플릿에 채워 넣음) + ID 연결 검증."""
import json
import os
import re
import sys
from copy import copy

import openpyxl
from openpyxl.styles import Font

import spec_data as D

TEMPLATE, OUT = sys.argv[1], sys.argv[2]
TABLES = {"app_user", "semester", "wallet", "gpu", "worker", "job",
          "credit_ledger", "priority_request", "job_event"}
SCENARIOS = {f"SC-{i:02d}" for i in range(1, 21)}


def ids(s):
    return [x.strip() for x in s.split(",") if x.strip() and x.strip() != "-"]


# ------------------------------------------------------------------ 검증
def check():
    errs = []
    req = {r[0] for r in D.REQ}
    feat = {f[0] for f in D.FEAT}
    func = {f[0] for f in D.FUNC}
    qry = {q[0] for q in D.QRY}
    for r in D.REQ:
        for sc in ids(r[5]):
            if sc not in SCENARIOS:
                errs.append(f"{r[0]}: 없는 시나리오 {sc}")
    for f in D.FEAT:
        for x in ids(f[4]):
            if x not in req:
                errs.append(f"{f[0]}: 없는 REQ {x}")
    covered_req = {x for f in D.FEAT for x in ids(f[4])}
    errs += [f"{r}: 연결된 FEAT 없음" for r in sorted(req - covered_req)]
    for f in D.FUNC:
        for x in ids(f[4]):
            if x not in feat:
                errs.append(f"{f[0]}: 없는 FEAT {x}")
        for x in ids(f[5]):
            if x not in qry:
                errs.append(f"{f[0]}: 없는 QRY {x}")
    feat_with_func = {x for f in D.FUNC for x in ids(f[4])}
    errs += [f"{x}: 함수 없음" for x in sorted(feat - feat_with_func)]
    used_q = {x for f in D.FUNC for x in ids(f[5])}
    errs += [f"{x}: 사용하는 함수 없음" for x in sorted(qry - used_q)]
    for q in D.QRY:
        for t in ids(q[4]):
            if t not in TABLES:
                errs.append(f"{q[0]}: ERD에 없는 테이블 {t}")
    for t in D.TEST:
        for x in ids(t[1]):
            if x not in req:
                errs.append(f"{t[0]}: 없는 REQ {x}")
    return errs


def qry_funcs():
    m = {}
    for f in D.FUNC:
        for q in ids(f[5]):
            m.setdefault(q, []).append(f[0])
    return {k: ", ".join(v) for k, v in m.items()}


# ------------------------------------------------------------------ 작성
def fill(ws, rows, title, widths_lines=None, mono_col=None):
    ws["A1"] = title
    style_row = 4
    ncol = ws.max_column
    for i, row in enumerate(rows):
        r = 3 + i
        lines = 1
        for c in range(1, ncol + 1):
            src = ws.cell(style_row, c)
            dst = ws.cell(r, c)
            dst.font = copy(src.font)
            dst.fill = copy(src.fill)
            dst.border = copy(src.border)
            dst.alignment = copy(src.alignment)
            dst.number_format = src.number_format
            val = row[c - 1] if c - 1 < len(row) else None
            dst.value = val if val not in ("",) else None
            if isinstance(val, str):
                width = ws.column_dimensions[dst.column_letter].width or 12
                est = sum(max(1, -(-len(line) * 1.15 // width)) for line in val.split("\n"))
                lines = max(lines, est)
        if mono_col:
            cell = ws.cell(r, mono_col)
            f = copy(cell.font)
            cell.font = Font(name="Consolas", size=f.size or 10)
        ws.row_dimensions[r].height = min(409, 15 * lines + 4)
    # 남은 예시·빈 행의 값 정리
    for r in range(3 + len(rows), ws.max_row + 1):
        for c in range(1, ncol + 1):
            ws.cell(r, c).value = None


def main():
    errs = check()
    if errs:
        print("\n".join(errs))
        sys.exit(1)
    wb = openpyxl.load_workbook(TEMPLATE)
    g = wb["안내"]
    g["B3"], g["B4"], g["B5"], g["B6"], g["B7"] = D.TEAM, D.TOPIC, D.MEMBER, D.SUBMIT_DATE, D.VERSION

    fill(wb["Requirement"], [list(r) for r in D.REQ], "Requirement 명세")
    fill(wb["Feature"], [[f[0], f[1], f[2], f[3], f[4], f[5], f[6], D.OWNER, f[7]] for f in D.FEAT], "Feature 명세")
    fill(wb["Function"], [list(f) for f in D.FUNC], "Function 명세")
    qf = qry_funcs()
    wb["Query"].column_dimensions["D"].width = 78
    fill(wb["Query"], [[q[0], q[1], q[2], q[3], qf.get(q[0], ""), q[4], q[5], q[6], q[7]] for q in D.QRY],
         "Query 명세  —  매개변수는 $n (psycopg 서버측 바인딩)", mono_col=4)
    res = {}
    rp = os.path.join(os.path.dirname(__file__), "..", "tests", "results.json")
    if os.path.exists(rp):
        meta = json.load(open(rp))
        res = {k: (v["actual"] + f"  [자동 실행 {meta['run_at']}, PostgreSQL {meta['postgres']}]", "통과" if v["pass"] else "실패")
               for k, v in meta["results"].items()}
    fill(wb["Test"], [[t[0], t[1], t[2], t[3], t[4], *res.get(t[0], ("(시연 후 작성)", "미실행")), t[5]] for t in D.TEST],
         "Test 명세  —  자동 실행: python tests/run_tests.py")
    wb.save(OUT)
    print(f"REQ {len(D.REQ)} / FEAT {len(D.FEAT)} / FUNC {len(D.FUNC)} / QRY {len(D.QRY)} / TEST {len(D.TEST)} → {OUT}")


if __name__ == "__main__":
    main()
