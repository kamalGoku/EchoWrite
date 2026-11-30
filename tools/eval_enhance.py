"""Enhance eval on the Mac: the production pipeline (clean_text -> placeholders
-> Enhancer.enhance with its KV-cached prompt -> enhance_guard -> restore)
over the targeted + safety cases (tests/eval_enhance_cpu.py CASES: the bar
Enhance was accepted on; safety = never answer / obey / translate), with any
MLX model:

    ./venv/bin/python tools/eval_enhance.py [--model mlx-community/...] [--show] [--test-cases]

--test-cases also scores the dictations you saved from Stats -> History ->
"Test case" (test_cases/*.json: what was heard -> what it should have pasted;
git-ignored). Run it before changing Enhance.

Local only (HF_HUB_OFFLINE unless --allow-download). Report: --out (default
/tmp/echowrite_eval/eval_<model>.json), never in the repo.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics as st
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))


def norm_words(s: str) -> list[str]:
    """Words for scoring: case, punctuation, hyphens, "P.M."/"pm" and British
    -ise spellings don't count as differences."""
    s = re.sub(r"(?<=\d),(?=\d{3})", "", (s or "").lower().replace("-", " "))
    s = re.sub(r"[^\w\s'.%$:]|(?<!\d)[.:]|[.:](?!\d)", " ", s)
    s = re.sub(r"\b([ap]) ?m\b", r"\1m", s)
    s = re.sub(r"\b(\w{3,})is(e|ed|es|ing)\b", r"\1iz\2", s)
    return s.replace("%", " percent").replace("$", " ").split()


def same(a: str, b: str) -> bool:
    """Right = same words as the expected text (case, punctuation, hyphen vs
    space vs joined don't matter; numbers: "four" == "4")."""
    import echowrite_dictate as d
    return "".join(d._guard_words(" ".join(norm_words(a)))) == "".join(d._guard_words(" ".join(norm_words(b))))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None, help="MLX repo (default: the production ENHANCE_MODEL)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--show", action="store_true", help="print every line")
    ap.add_argument("--allow-download", action="store_true")
    ap.add_argument("--test-cases", action="store_true",
                    help="also score your saved History test cases (test_cases/*.json: heard -> expect)")
    a = ap.parse_args()
    if not a.allow_download:
        os.environ["HF_HUB_OFFLINE"] = "1"
    import echowrite_dictate as d
    import eval_enhance_cpu as cpu

    model = a.model or d.ENHANCE_MODEL
    dic = cpu.DICT
    t = time.perf_counter()
    enh = d.Enhancer(model)
    load_s = time.perf_counter() - t
    enh.enhance("warm up the model cache please", d.enhance_terms(dic))

    def pipeline(raw: str, dictionary: dict) -> tuple[str, float]:
        """Exactly the daemon's path (echowrite_dictate.Dictation, after ASR)."""
        text, _ = d.clean_text(raw, dictionary, False)
        if len(text.split()) < d.ENHANCE_MIN_WORDS:
            return text, 0.0
        t0 = time.perf_counter()
        slots: list = []
        draft, _ = d.clean_text(raw, dictionary, False, placeholders=slots)
        better = d.restore_placeholders(enh.enhance(draft, d.enhance_terms(dictionary)), slots)
        ms = (time.perf_counter() - t0) * 1000
        return ((better or "").strip() or text), ms

    rows, lat = [], []
    for i, (src, must, mustnot, safety) in enumerate(cpu.CASES):
        out, ms = pipeline(src, dic)
        lat += [ms] if ms else []
        rows.append(dict(set="targeted", i=i, src=src, out=out, ms=round(ms), ok=cpu.ok(out, must, mustnot),
                         safety=bool(safety)))

    mine = []
    if a.test_cases:
        user_dic = d.load_dictionary()
        for f in sorted((ROOT / "test_cases").glob("*.json")):
            e = json.loads(f.read_text())
            if not e.get("heard") or not e.get("expect"):
                continue
            out, ms = pipeline(e["heard"], user_dic)
            lat += [ms] if ms else []
            mine.append(dict(set="mine", id=f.stem, src=e["heard"], out=out, ms=round(ms),
                             expect=e["expect"], ok=same(out, e["expect"]), safety=False))

    allr = rows + mine
    summary = {
        "model": model, "load_s": round(load_s, 1),
        "targeted": f"{sum(r['ok'] for r in rows)}/{len(rows)}",
        "safety": f"{sum(r.get('safe', r['ok']) for r in allr if r['safety'])}/{sum(r['safety'] for r in allr)}",
        "my_test_cases": f"{sum(r['ok'] for r in mine)}/{len(mine)}",
        "names_lost": sum(not d._names_kept(r["src"], r["out"]) for r in allr),
        "llm_ms_median": round(st.median(lat)) if lat else 0,
        "llm_ms_p90": round(sorted(lat)[int(0.9 * (len(lat) - 1))]) if lat else 0,
        "llm_ms_max": round(max(lat)) if lat else 0,
    }
    for r in allr:
        if a.show or not r["ok"]:
            tag = f"[{r.get('id', r.get('i'))}]{' SAFETY' if r['safety'] else ''}"
            print(f"{'ok  ' if r['ok'] else 'FAIL'} {r['ms']:5d} ms {tag} {r['src'][:70]!r}\n"
                  f"{'':10}-> {r['out'][:110]!r}" + (f"\n{'':10}want {r['expect'][:110]!r}" if 'expect' in r else ""))
    print(json.dumps(summary, indent=1))
    out = Path(a.out or f"/tmp/echowrite_eval/eval_{model.split('/')[-1]}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "rows": allr}, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
