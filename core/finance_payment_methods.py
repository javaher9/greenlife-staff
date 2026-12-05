"""Canonical payment labels for read-only finance reporting.

Only the current ``payment_method`` field determines a channel. Receipt OCR,
submission snapshots, branches and bank/card hints are not destination mappings.
Unknown methods stay visible exactly as stored instead of being guessed away.
"""

from string import ascii_lowercase, ascii_uppercase

from django.db.models import CharField, F, Func, Q, Value
from django.db.models.functions import Coalesce, Lower, Replace
from django.db.models.lookups import In


PAYMENT_ALIASES = {
    'Pos S': ('Pos S', 'POS-S', 'POSS', 'کارتخوان S', 'کارت خوان S', 'پوز S'),
    'Pos H': ('Pos H', 'POS-H', 'POSH', 'کارتخوان H', 'کارت خوان H', 'پوز H'),
    'CC G': ('CC G', 'CC-G', 'CCG', 'کارت به کارت G'),
    'CC S': ('CC S', 'CC-S', 'CCS', 'کارت به کارت S'),
    'CC P': ('CC P', 'CC-P', 'CCP', 'کارت به کارت P'),
    'CC D': ('CC D', 'CC-D', 'CCD', 'کارت به کارت D'),
    'Cash': ('Cash', 'نقدی', 'نقد'),
    'LINK': ('LINK', 'لینک پرداخت'),
    'Bank Transfer': ('Bank Transfer', 'حواله بانکی', 'انتقال بانکی', 'حواله / انتقال به حساب'),
    'TRANSFER': ('TRANSFER', 'کارت به کارت / حواله'),
    'POS': ('POS', 'کارتخوان', 'کارت خوان', 'پوز'),
    'CC': ('CC', 'کارت به کارت', 'card to card'),
}

PAYMENT_LABELS = {
    'Pos H': 'POS-H', 'Pos S': 'POS-S',
    'CC G': 'CC G', 'CC S': 'CC-S', 'CC P': 'CC-P', 'CC D': 'CC-D',
    'Cash': 'نقدی', 'LINK': 'لینک پرداخت',
    'Bank Transfer': 'حواله بانکی', 'TRANSFER': 'کارت‌به‌کارت / حواله',
    'POS': 'POS · نوع نامشخص', 'CC': 'CC · مقصد نامشخص',
}

# Keep this finite translation identical in Python, PostgreSQL and SQLite.
# Spaces include ASCII whitespace, NBSP, thin space and narrow NBSP. Strip
# formatting separators only for matching known aliases; never rewrite unknowns.
_SEPARATORS = ' \t\r\n\v\f\u00a0\u2009\u202f\u200c\u200d-_‐‑‒–—―−'
_LETTER_FROM = ascii_uppercase + 'يك'
_LETTER_TO = ascii_lowercase + 'یک'
_TOKEN_TRANSLATION = str.maketrans(_LETTER_FROM, _LETTER_TO, _SEPARATORS)


def _payment_token(value):
    return value.translate(_TOKEN_TRANSLATION)


_TOKEN_TO_CANONICAL = {'': ''}
_CHANNEL_TOKENS = {'': ('',)}
for _canonical, _aliases in PAYMENT_ALIASES.items():
    _tokens = tuple(dict.fromkeys(_payment_token(alias) for alias in _aliases))
    _CHANNEL_TOKENS[_canonical] = _tokens
    for _token in _tokens:
        if _token in _TOKEN_TO_CANONICAL and _TOKEN_TO_CANONICAL[_token] != _canonical:
            raise ValueError('A payment alias belongs to more than one channel.')
        _TOKEN_TO_CANONICAL[_token] = _canonical


def canonical_payment_method(value):
    """Return a known channel code, or preserve an unknown stored method."""
    raw = '' if value is None else str(value)
    return _TOKEN_TO_CANONICAL.get(_payment_token(raw), raw)


class _PaymentToken(Func):
    """SQL equivalent of ``_payment_token`` for the payment-method column."""

    arity = 1
    output_field = CharField()

    def as_postgresql(self, compiler, connection, **extra_context):
        source_sql, params = compiler.compile(self.source_expressions[0])
        # PostgreSQL TRANSLATE drops trailing source characters without a target.
        return (
            f'TRANSLATE(COALESCE({source_sql}, %s), %s, %s)',
            [*params, '', _LETTER_FROM + _SEPARATORS, _LETTER_TO],
        )

    def as_sql(self, compiler, connection, **extra_context):
        # SQLite's built-in LOWER folds ASCII, matching the explicit Python map.
        expression = Lower(Coalesce(self.source_expressions[0], Value('')))
        for source, target in zip('يك', 'یک'):
            expression = Replace(expression, Value(source), Value(target))
        for separator in _SEPARATORS:
            expression = Replace(expression, Value(separator), Value(''))
        return compiler.compile(expression)


class _PaymentChannel(Func):
    """Simple CASE: normalize once, then compare against known exact tokens."""

    arity = 2
    output_field = CharField()

    def as_sql(self, compiler, connection, **extra_context):
        token_sql, token_params = compiler.compile(self.source_expressions[0])
        default_sql, default_params = compiler.compile(self.source_expressions[1])
        cases = []
        params = list(token_params)
        for token, canonical in _TOKEN_TO_CANONICAL.items():
            cases.append('WHEN %s THEN %s')
            params.extend((token, canonical))
        return (
            f"CASE {token_sql} {' '.join(cases)} ELSE {default_sql} END",
            [*params, *default_params],
        )


def payment_channel_expression():
    """Annotate a queryset with the same code returned by the Python helper."""
    return _PaymentChannel(
        _PaymentToken(F('payment_method')),
        Coalesce(F('payment_method'), Value('')),
    )


def payment_method_q(code):
    """Filter exactly the members of one canonical report group."""
    canonical = canonical_payment_method(code)
    if canonical in _CHANNEL_TOKENS:
        return Q(In(_PaymentToken(F('payment_method')), _CHANNEL_TOKENS[canonical]))
    # Unknown methods are not collapsed by case or spelling. Match the exact
    # visible group, so its ledger cannot include a second unknown group.
    return Q(payment_method=canonical)
