#!/usr/bin/env bash
# 폴더 안 문서를 모두 마크다운으로 변환한다.
# 사용법: convert_all.sh <입력폴더> [출력폴더(기본: 입력폴더)]
set -euo pipefail
src="${1:?입력 폴더를 지정하세요}"
dst="${2:-$src}"
command -v markitdown >/dev/null || pip install -q 'markitdown[all]'
mkdir -p "$dst"
ok=0; fail=0
while IFS= read -r -d '' f; do
  base="$(basename "${f%.*}")"
  out="$dst/$base.md"
  if markitdown "$f" -o "$out" 2>/dev/null && [ -s "$out" ]; then
    echo "OK   $f -> $out"; ok=$((ok+1))
  else
    echo "FAIL $f (비어 있음: 스캔본이거나 지원하지 않는 형식일 수 있음)"; fail=$((fail+1))
  fi
done < <(find "$src" -maxdepth 1 -type f \( -iname '*.pdf' -o -iname '*.docx' -o -iname '*.pptx' \
  -o -iname '*.xlsx' -o -iname '*.xls' -o -iname '*.html' -o -iname '*.htm' -o -iname '*.epub' \
  -o -iname '*.csv' -o -iname '*.json' -o -iname '*.xml' \) -print0)
echo "완료: 성공 $ok, 실패 $fail"
