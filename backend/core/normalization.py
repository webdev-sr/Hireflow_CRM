"""Canonical normalization helpers for candidate intake and data quality."""
import re

SKILL_ALIASES = {
    "js": "javascript",
    "ecmascript": "javascript",
    "ts": "typescript",
    "py": "python",
    "python3": "python",
    "react.js": "react",
    "reactjs": "react",
    "node": "node.js",
    "nodejs": "node.js",
    "drf": "django rest framework",
    "django-rest-framework": "django rest framework",
    "postgres": "postgresql",
    "psql": "postgresql",
    "my sql": "mysql",
    "rest apis": "rest api",
    "restful api": "rest api",
    "restful apis": "rest api",
    "html5": "html",
    "css3": "css",
    "k8s": "kubernetes",
    "gcp": "google cloud",
    "google cloud platform": "google cloud",
    "ml": "machine learning",
    "ai": "artificial intelligence",
    "cpp": "c++",
    "csharp": "c#",
}


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def normalize_name(name: str) -> str:
    cleaned = re.sub(r"\s+", " ", (name or "").strip())
    if not cleaned:
        return ""
    return " ".join(part[:1].upper() + part[1:].lower() if part else "" for part in cleaned.split(" "))


def normalize_phone(phone: str, default_country_code: str = "+91") -> str:
    """Normalize phone numbers to E.164-like format, defaulting to India (+91).

    Returns "" for blank input. Raises ValueError for clearly invalid numbers.
    """
    raw = (phone or "").strip()
    if not raw:
        return ""
    has_plus = raw.startswith("+")
    digits = re.sub(r"\D", "", raw)
    if not digits:
        raise ValueError("Invalid phone number.")

    if has_plus:
        if 7 <= len(digits) <= 15:
            return f"+{digits}"
        raise ValueError("Invalid international phone number length.")

    # Default country code: India (+91)
    if len(digits) == 10:
        return f"{default_country_code}{digits}"
    if len(digits) == 11 and digits.startswith("0"):
        return f"{default_country_code}{digits[1:]}"
    if len(digits) == 12 and digits.startswith("91"):
        return f"+{digits}"
    if 7 <= len(digits) <= 15:
        return f"+{digits}"
    raise ValueError("Invalid phone number length.")


def normalize_skill(skill: str) -> str:
    cleaned = re.sub(r"\s+", " ", (skill or "").strip().lower())
    if not cleaned:
        return ""
    return SKILL_ALIASES.get(cleaned, cleaned)


def normalize_skills(skills) -> list[str]:
    if not skills:
        return []
    if isinstance(skills, str):
        parts = re.split(r"[,;]", skills)
    elif isinstance(skills, (list, tuple, set)):
        parts = list(skills)
    else:
        raise ValueError("Skills must be a list or comma-separated string.")

    result = []
    seen = set()
    for item in parts:
        canonical = normalize_skill(str(item))
        if canonical and canonical not in seen:
            seen.add(canonical)
            result.append(canonical)
    return result
