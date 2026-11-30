"""Presentation rules for consented patient intake answers.

Do not equate missing answers with explicit negative answers.
Keep raw clinical answers in their authorized medical record; only return
positive/clinically relevant entries for the compact physician summary.
"""
from collections.abc import Mapping


NEGATIVE = {"", "no", "false", "none", "0", "خیر", "ندارد", "هیچ‌کدام", "هیچ کدام"}
POSITIVE = {"yes", "true", "1", "بله"}


def _meaningful(value):
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return value.strip().casefold() not in NEGATIVE
    if isinstance(value, (list, tuple, set)):
        return any(_meaningful(item) for item in value)
    if isinstance(value, Mapping):
        return any(_meaningful(item) for item in value.values())
    return bool(value)


def _items(value):
    if not _meaningful(value):
        return []
    if isinstance(value, str):
        return [value.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if _meaningful(item)]
    return [str(value)]


def compact_medical_summary(answers):
    """Return only affirmative clinical data, with an explicit incomplete flag.

    Expected canonical intake keys:
      conditions, medications, allergies, safety_flags, required_screening_complete
    Unknown conditions are NEVER treated as 'no'.
    """
    answers = answers if isinstance(answers, Mapping) else {}
    sections = {
        "بیماری‌ها": _items(answers.get("conditions")),
        "داروها": _items(answers.get("medications")),
        "حساسیت‌ها": _items(answers.get("allergies")),
        "هشدارهای ایمنی": _items(answers.get("safety_flags")),
        "سابقه جراحی": _items(answers.get("surgery_type")),
        "زمان جراحی": _items(answers.get("surgery_when")),
        "توضیح بیماری دیگر": _items(answers.get("conditions_other")),
        "توضیح مورد ایمنی": _items(answers.get("safety_other")),
        "توضیح مراجع": _items(answers.get("comments")),
    }
    if answers.get("form_version") != "weight-loss-v2":
        sections["علت مراجعه"] = _items(answers.get("reasons"))
    # Weight-loss prompts support the physician's first-look overview.
    if answers.get('form_version') == 'weight-loss-v2':
        for label, key in (
            ("هدف مراجعه", "goal"), ("ناحیه هدف", "body_area"),
            ("وزن فعلی (کیلوگرم)", "current_weight"),
            ("وزن هدف (کیلوگرم)", "target_weight"),
            ("سابقه درمان لاغری", "previous_treatments"),
            ("اشتها", "appetite"), ("عادت غذایی", "eating_habits"),
            ("فعالیت", "activity"), ("خواب", "sleep"),
        ):
            if _meaningful(answers.get(key)):
                sections[label] = _items(answers[key])
    for label, key in (("وضعیت بیماری‌ها", "conditions_status"), ("وضعیت ایمنی", "safety_status"), ("وضعیت دارو", "medication_status"), ("وضعیت حساسیت", "allergy_status")):
        if answers.get(key) in ("نامشخص", "اطلاع ندارم"):
            sections[label] = ["نیازمند بررسی پزشک"]
    if answers.get("form_version") == "weight-loss-v2":
        if answers.get("mental_state") not in ("", None, "حال روحی خوب"):
            sections["وضعیت روحی اظهارشده"] = _items(answers.get("mental_state"))
        if answers.get("hopelessness") in ("گاهی", "بیشتر روزها"):
            sections["نیاز به گفت‌وگوی محرمانه درباره ناامیدی"] = _items(answers.get("hopelessness"))
        elif answers.get("hopelessness") == "ترجیح می‌دهم پاسخ ندهم":
            sections["وضعیت روحی"] = ["ترجیح به پاسخ ندادن"]
    return {
        "sections": {label: values for label, values in sections.items() if values},
        "screening_incomplete": answers.get("required_screening_complete") is not True,
    }
