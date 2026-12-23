"""Deterministic, explainable skill matching engine with alias and negation handling."""
import re
from .normalization import SKILL_ALIASES, normalize_skill

ALGORITHM_VERSION = "v1.0"
RECOMMENDED_THRESHOLD = 60.0

# Build reverse map: canonical skill -> set of all recognized surface terms (canonical + aliases).
_CANONICAL_TERMS: dict[str, set[str]] = {}
for _alias, _canonical in SKILL_ALIASES.items():
    _CANONICAL_TERMS.setdefault(_canonical, {_canonical}).add(_alias)

_CLAUSE_SPLIT_RE = re.compile(
    r"(?:[.!?;()]|\bbut\b|\bhowever\b|\balthough\b|\bthough\b|\bwhile\b|\bwhereas\b)",
    re.IGNORECASE,
)

_PRE_NEGATION_RE = re.compile(
    r"(?:^|[\s,:])(?:no|not|never|without|zero|none|neither|nor|lack(?:s|ing|ed)?|"
    r"missing|haven't|hasn't|don't|doesn't|didn't|cannot|can't|won't|unfamiliar|"
    r"no\s+prior|no\s+hands[- ]on|limited\s+to\s+no)\b",
    re.IGNORECASE,
)

_POST_NEGATION_RE = re.compile(
    r"^\s*(?:[:\-–—]\s*(?:none|no|n/a|0|nil|not\s+used|not\s+known|missing)|"
    r"(?:is|was)?\s*(?:not\s+(?:used|known|familiar|required|applicable)|missing|none))\b",
    re.IGNORECASE,
)


def get_terms_for_skill(skill: str) -> list[str]:
    canonical = normalize_skill(skill)
    terms = set(_CANONICAL_TERMS.get(canonical, {canonical}))
    terms.add(canonical)
    raw = (skill or "").strip().lower()
    if raw:
        terms.add(raw)
    return sorted(terms, key=len, reverse=True)


def _skill_pattern(skill: str) -> re.Pattern:
    terms = get_terms_for_skill(skill)
    alt = "|".join(re.escape(t) for t in terms)
    # Whole-token boundary that treats '+', '#', and alphanumeric chars as part of the token
    # so "java" never matches "javascript" and "c" never matches "c++" or "c#".
    return re.compile(rf"(?<![a-z0-9+#])({alt})(?![a-z0-9+#])", re.IGNORECASE)


def _clause_around(text: str, start: int, end: int) -> tuple[str, int, int]:
    """Return the local clause containing [start:end] and adjusted offsets."""
    left = 0
    right = len(text)
    for m in _CLAUSE_SPLIT_RE.finditer(text):
        if m.end() <= start:
            left = m.end()
        elif m.start() >= end:
            right = m.start()
            break
    return text[left:right], start - left, end - left


def is_negated_mention(line: str, match_start: int, match_end: int) -> bool:
    """Detect whether a skill mention in a line is negated."""
    clause, rel_start, rel_end = _clause_around(line, match_start, match_end)
    before = clause[:rel_start]
    # Keep a reasonable lookback window (~6 words / 50 chars) so distant negations don't bleed across.
    before_window = before[-50:]
    if _PRE_NEGATION_RE.search(before_window):
        return True
    after_window = clause[rel_end : rel_end + 30]
    if _POST_NEGATION_RE.search(after_window):
        return True
    return False


def find_resume_text_evidence(skill: str, resume_text: str) -> tuple[bool, str | None]:
    """Search resume text line-by-line for a positive (non-negated) skill mention.

    Returns (matched, evidence_or_note).
    """
    pattern = _skill_pattern(skill)
    negated_line = None
    for raw_line in (resume_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        for m in pattern.finditer(line):
            if is_negated_mention(line, m.start(), m.end()):
                if negated_line is None:
                    negated_line = line
            else:
                return True, line
    if negated_line is not None:
        return False, f"Negated mention ignored: {negated_line}"
    return False, None


def compute_match(
    *,
    job_skills: list[dict],
    candidate_skills: list[str] | None = None,
    parsed_skills: list[str] | None = None,
    resume_text: str = "",
) -> dict:
    """Compute weighted required-skill match score and per-skill explainable rows.

    job_skills items: {"skill": str, "importance": "REQUIRED"|"PREFERRED", "weight": float}
    Score = (sum of weights of matched required skills / sum of all required weights) x 100.
    """
    profile_map: dict[str, str] = {}
    for s in candidate_skills or []:
        norm = normalize_skill(s)
        if norm and norm not in profile_map:
            profile_map[norm] = str(s).strip()

    parsed_map: dict[str, str] = {}
    for s in parsed_skills or []:
        norm = normalize_skill(s)
        if norm and norm not in parsed_map:
            parsed_map[norm] = str(s).strip()

    ordered_job_skills = sorted(
        job_skills,
        key=lambda item: (0 if item.get("importance") == "REQUIRED" else 1, normalize_skill(item.get("skill", ""))),
    )

    rows = []
    total_required_weight = 0.0
    matched_required_weight = 0.0

    for item in ordered_job_skills:
        skill = normalize_skill(item.get("skill", ""))
        if not skill:
            continue
        importance = item.get("importance", "REQUIRED")
        weight = float(item.get("weight", 1.0) or 1.0)
        if weight <= 0:
            weight = 1.0

        matched = False
        source = None
        evidence = None

        if skill in profile_map:
            matched = True
            source = "candidate_profile"
            evidence = f"Listed on candidate profile ({profile_map[skill]})"
        elif skill in parsed_map:
            matched = True
            source = "parsed_resume"
            evidence = f"Extracted by resume parser ({parsed_map[skill]})"
        else:
            found, note = find_resume_text_evidence(skill, resume_text)
            if found:
                matched = True
                source = "resume_text"
                evidence = note
            elif note:
                evidence = note

        if importance == "REQUIRED":
            total_required_weight += weight
            if matched:
                matched_required_weight += weight

        rows.append({
            "skill": skill,
            "type": importance,
            "weight": weight,
            "matched": matched,
            "source": source,
            "evidence": evidence or "No mention",
        })

    score = round((matched_required_weight / total_required_weight) * 100.0, 2) if total_required_weight > 0 else 0.0
    return {
        "score": score,
        "recommended": score >= RECOMMENDED_THRESHOLD,
        "algorithm_version": ALGORITHM_VERSION,
        "rows": rows,
    }


def calculate_and_save_match(application) -> "MatchResult":
    """Compute and persist a MatchResult snapshot for the given Application."""
    from .models import MatchResult

    job_skill_items = [
        {
            "skill": link.skill.normalized_name,
            "importance": link.importance,
            "weight": link.weight,
        }
        for link in application.job.job_skills.select_related("skill").all()
    ]
    cand_skills = list(
        application.candidate.candidate_skills.select_related("skill").values_list(
            "skill__normalized_name", flat=True
        )
    )
    parsed_skills = (application.parsed or {}).get("skills", []) if isinstance(application.parsed, dict) else []

    result = compute_match(
        job_skills=job_skill_items,
        candidate_skills=cand_skills,
        parsed_skills=parsed_skills,
        resume_text=application.resume or "",
    )
    return MatchResult.objects.create(
        application=application,
        score=result["score"],
        matched_skills_json=result["rows"],
        algorithm_version=result["algorithm_version"],
    )
