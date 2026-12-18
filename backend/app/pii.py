"""De-identification before any external AI call."""
from __future__ import annotations

import re

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("[주민번호]", re.compile(r"\d{6}\s*-\s*[1-4]\d{6}")),
    ("[전화]", re.compile(r"(?:\+82[-\s]?)?0\d{1,2}[-\s.]?\d{3,4}[-\s.]?\d{4}")),
    ("[이메일]", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")),
    ("[주소]", re.compile(r"[가-힣]+(?:로|길)\s*\d+(?:번길)?(?:\s*\d+)?(?:-\d+)?")),
    ("[주소]", re.compile(r"[가-힣]+동\s*\d+(?:-\d+)?\s*번지?")),
    ("[주소]", re.compile(r"\d+\s*동\s*\d+\s*호")),
    ("[주소]", re.compile(r"\d{2,4}\s*호(?=[^가-힣]|$)")),
    ("[기관]", re.compile(r"[가-힣A-Za-z0-9]{2,}(?:대학교병원|대학병원|병원|의원|한의원|요양원|요양병원|치과)")),
    ("[건물]", re.compile(r"[가-힣A-Za-z0-9]{2,}(?:아파트|빌라|맨션|오피스텔|타워)")),
]

RESIDUAL = [re.compile(r"\d{6,}"), re.compile(r"@"), re.compile(r"\d{2,4}-\d{3,4}-\d{4}")]


def _name_variants(name: str) -> list[str]:
    out = [name]
    if len(name) >= 3:
        out.append(name[1:])  # given name
    return out


def deidentify(text: str, names: list[str]) -> tuple[str, bool]:
    """Return (scrubbed_text, ok). ok=False means identifiable info remains → stop external analysis."""
    if not text:
        return "", True
    out = text
    for repl, pat in PATTERNS:
        out = pat.sub(repl, out)
    for n in sorted({v for nm in names if nm for v in _name_variants(nm)}, key=len, reverse=True):
        out = out.replace(n, "[이름]")
    # "OOO 씨/님" style names not in DB
    out = re.sub(r"(?<![가-힣])[가-힣]{3}(?=\s?(?:씨|님께서|님이|님은|님의|님))", "[이름]", out)
    ok = not any(p.search(out) for p in RESIDUAL) and not any(n and n in out for n in names)
    return out, ok
