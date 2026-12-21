#!/usr/bin/env bash
# Run manually from an integration checkout containing both commits. Use a new disposable directory.
set -euo pipefail
root=$(git rev-parse --show-toplevel)
here="$root/evaluations/two_week_comparison"
d=$(mktemp -d "${TMPDIR:-/tmp}/mb-paired-XXXXXXXX")
echo "Scratch directory: $d"
cp "$here"/{cases.py,profiles.json,protocol.md,run.py,score.py,diagnostics.py,paired.py} "$d/"
uv=${UV:-uv}
for slot in old new; do
  sha=3942c717054460638f8ae7e4d4a1dfc334cfcacc
  if [ "$slot" = new ]; then sha=98ed6ca619b6785f2d4fb2a1a486d420ffaa5b84; fi
  t="$d/$slot"
  mkdir "$t"
  git -C "$root" archive "$sha" -- LICENSE README.md architecture/memory-contract.schema.json migrations \
      src pyproject.toml plugins/membrain uv.lock | tar x -C "$t"
  (
    cd "$t"
    "$uv" build --wheel --out-dir "$t/dist"
    "$uv" venv --python 3.12 "$t/plugin"
    "$uv" export --locked --no-dev --no-emit-project --extra embedded --no-hashes --no-header \
        -o requirements.txt >/dev/null
    "$uv" pip install --python "$t/plugin/bin/python" -r requirements.txt "$t"/dist/*.whl
    "$uv" pip list --python "$t/plugin/bin/python" > installed.txt
    sha256sum dist/*.whl
  )
done
diff "$d"/{old,new}/installed.txt
diff "$d"/{old,new}/uv.lock
"$uv" venv --python 3.12 "$d/meter"
"$uv" pip install --python "$d/meter/bin/python" tiktoken==0.14.0
cd "$d";mkdir -p work logs;orig="$PATH"
run_case(){
 arm="$1"; i="$2"; setname="$3"; trial="$4"
 slot=new; if [ "$arm" = old ];then slot=old; fi
 export VIRTUAL_ENV="$d/$slot/plugin" PATH="$d/$slot/plugin/bin:$orig" TMPDIR="$d/work" PYTHONDONTWRITEBYTECODE=1
 key="$trial-$arm-$i"
 "$d/$slot/plugin/bin/python" -IBu run.py "$arm" "$i" "$setname.json" "logs/$key.json.gz" 2>"logs/$key.err" || { tail -15 "logs/$key.err"|cut -c1-208; exit 1; }
}
sha256sum cases.py profiles.json protocol.md run.py >freeze
for i in 0 1 2 3 4 5 6 7; do
 case "$i" in
  0|6) arms='old common full';;
  1) arms='common full old';;
  2) arms='full old common';;
  3|7) arms='full common old';;
  4) arms='old full common';;
  5) arms='common old full';;
 esac
 for arm in $arms;do run_case "$arm" "$i" profiles bench;done
done
cd "$d";export TIKTOKEN_CACHE_DIR="$d/bpe" PYTHONDONTWRITEBYTECODE=1
unset VIRTUAL_ENV
meter/bin/python -B score.py logs >details.json
meter/bin/python -B diagnostics.py logs >extras.json
meter/bin/python -B paired.py details.json extras.json >results.json
echo "Text-free summary: $d/results.json"
