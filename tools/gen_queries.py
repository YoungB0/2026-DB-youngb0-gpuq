"""tools/spec_data.py(명세 원본)의 QRY 목록에서 gpuq/queries.py를 만든다. 명세와 코드의 SQL이 항상 같도록."""
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
import spec_data as D
out = ['"""자동 생성 파일: tools/gen_queries.py 가 tools/spec_data.py 의 Query 명세에서 만든다. 직접 수정하지 말 것."""', "", "SQL = {"]
for q in D.QRY:
    if q[0] in ("QRY-45", "QRY-46"):
        continue
    out.append(f"    {q[0]!r}: {q[3]!r},  # {q[1]}")
out.append("}")
open(os.path.join(os.path.dirname(__file__), "..", "src", "gpuq", "queries.py"), "w", encoding="utf-8").write("\n".join(out) + "\n")
print(len(out) - 4, "queries")
