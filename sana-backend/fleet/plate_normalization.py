import re


_TRANSLATION = str.maketrans({
    **{chr(0x06F0 + digit): str(digit) for digit in range(10)},
    **{chr(0x0660 + digit): str(digit) for digit in range(10)},
    '\u064a': '\u06cc',  # Arabic yeh -> Persian yeh
    '\u0643': '\u06a9',  # Arabic kaf -> Persian kaf
})
_SEPARATORS = re.compile(r'[\\s\\-\\u2010-\\u2015]+')


def normalize_vehicle_plate(value):
    """Return a stable comparison key without changing the displayed plate."""
    normalized = str(value or '').translate(_TRANSLATION)
    normalized = _SEPARATORS.sub('', normalized)
    return normalized
