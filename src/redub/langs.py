# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""ISO 639-2 (as tagged in video files) -> (639-1 code, English name)."""
LANGS = {
 "eng": ("en", "English"), "heb": ("he", "Hebrew"), "ara": ("ar", "Arabic"), "dan": ("da", "Danish"),
 "deu": ("de", "German"), "spa": ("es", "Spanish"), "fin": ("fi", "Finnish"), "fra": ("fr", "French"),
 "hin": ("hi", "Hindi"), "ind": ("id", "Indonesian"), "ita": ("it", "Italian"), "kor": ("ko", "Korean"),
 "nob": ("no", "Norwegian"), "nld": ("nl", "Dutch"), "pol": ("pl", "Polish"), "por": ("pt", "Portuguese"),
 "rus": ("ru", "Russian"), "swe": ("sv", "Swedish"), "tur": ("tr", "Turkish"), "zho": ("zh", "Chinese"),
 "jpn": ("ja", "Japanese"), "ukr": ("uk", "Ukrainian"), "ces": ("cs", "Czech"), "ell": ("el", "Greek"),
 "hun": ("hu", "Hungarian"), "ron": ("ro", "Romanian"), "tha": ("th", "Thai"), "vie": ("vi", "Vietnamese"),
 "urd": ("ur", "Urdu"), "ben": ("bn", "Bengali"), "tam": ("ta", "Tamil"), "tel": ("te", "Telugu"),
 "fas": ("fa", "Persian"), "bul": ("bg", "Bulgarian"), "hrv": ("hr", "Croatian"), "cat": ("ca", "Catalan"),
}
ALIAS = {"ger": "deu", "fre": "fra", "chi": "zho", "dut": "nld", "cze": "ces", "gre": "ell",
         "rum": "ron", "per": "fas", "nor": "nob"}
_SHORT = {v[0]: k for k, v in LANGS.items()}


def norm(code):
    code = (code or "").lower().split("-")[0]
    return ALIAS.get(code) or _SHORT.get(code) or code


def short(code):
    code = norm(code)
    return LANGS[code][0] if code in LANGS else code


def name(code):
    code = norm(code)
    return LANGS[code][1] if code in LANGS else (code or "Unknown")
