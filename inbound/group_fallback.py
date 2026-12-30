import re

EXTENSION = re.compile(r'\A1[0-9]{2,5}\Z')


def current_fallback(rows):
    selected = [r for r in rows if r.get('backup')]
    if len(selected) > 1:
        raise ValueError('فهرست پشتیبان ناسازگار است؛ ابتدا بررسی شود.')
    if not selected:
        return ''
    ext = selected[0].get('extension', '')
    if not isinstance(ext, str) or not EXTENSION.fullmatch(ext):
        raise ValueError('داخلی پشتیبان نامعتبر است؛ ابتدا بررسی شود.')
    return ext


def fallback_options(rows, eligible_ids):
    """Only existing, exact linked roster entries; retain a legacy selection."""
    opts = []
    for r in rows:
        ext = r.get('extension', '')
        if isinstance(ext, str) and EXTENSION.fullmatch(ext) and (r.get('employee') in eligible_ids or r.get('backup')):
            if sum(other.get('extension') == ext for other in rows) == 1:
                opts.append((ext, f"{r.get('name', '')} · {ext}"))
    return opts


def apply_group_fallback(previous, values, selected, eligible_ids):
    """Map one explicit group control to the existing backup flag.
    No implicit selection, duplicate active identities or auto-enable.
    A new selection can only designate an existing disabled, linked row.
    """
    before = current_fallback(previous)
    if selected is None or not isinstance(selected, str):
        raise ValueError('گزینه پشتیبان کال‌سنتر را مشخص کنید.')
    if selected and not EXTENSION.fullmatch(selected):
        raise ValueError('داخلی پشتیبان نامعتبر است.')
    # Changing a live backup into a primary is not a cosmetic change.
    if selected != before and any(r.get('backup') and r.get('enabled') for r in previous):
        raise ValueError('ابتدا دریافت ورودی پشتیبان قبلی را خاموش و ذخیره کنید.')
    if selected:
        old = [r for r in previous if r.get('extension') == selected]
        new = [r for r in values if r.get('extension') == selected]
        if len(old) != 1 or len(new) != 1 or old[0].get('employee') != new[0].get('employee'):
            raise ValueError('داخلی و حساب پشتیبان باید قبلاً ثبت و بدون تغییر باشند.')
        if selected != before and (old[0].get('employee') not in eligible_ids or old[0].get('enabled') or new[0].get('enabled')):
            raise ValueError('پشتیبان جدید باید داخلی ثبت‌شده، دارای حساب و خاموش باشد.')
    # Do not trust any old or tampered per-row backup form value.
    return [dict(r, backup=bool(selected and r.get('extension') == selected)) for r in values]


def validate_owner_extensions(extensions, call_center_numbers):
    """Owner plaque is standalone metadata; reject collisions with call-center rows."""
    if not isinstance(extensions, list) or len(extensions) > 20:
        raise ValueError('فهرست داخلی‌های شخصی نامعتبر است.')
    if any(not isinstance(ext, str) or not EXTENSION.fullmatch(ext) for ext in extensions):
        raise ValueError('شماره داخلی شخصی نامعتبر است.')
    if len(set(extensions)) != len(extensions) or set(extensions) & set(call_center_numbers):
        raise ValueError('شماره داخلی شخصی تکراری یا در فهرست کال‌سنتر است.')
    return list(extensions)


WORK_MODES = ('unknown', 'onsite', 'remote')


def row_work_mode(row):
    """Informational only. Geographic site does not prove presence or work mode."""
    if 'work_mode' in row:
        mode = row.get('work_mode')
        return mode if mode in WORK_MODES else 'unknown'
    return 'remote' if row.get('site') == 'دورکار' else 'unknown'


def remote_mode_after(previous, checked):
    """Checked means remote; unmarked never guesses onsite."""
    if checked is True:
        return 'remote'
    return 'onsite' if row_work_mode(previous) == 'onsite' else 'unknown'


def revision_matches(pre_read, locked, submitted):
    """A client cannot claim a future revision or bridge a concurrent update."""
    return type(pre_read) is int and type(locked) is int and pre_read == locked and submitted == str(pre_read)


def inbound_work_mode_allowed(row):
    """Marked remote staff are excluded until a separate reviewed override exists."""
    return row_work_mode(row) != 'remote'
