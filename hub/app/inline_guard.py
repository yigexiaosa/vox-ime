import re

_INVISIBLE = re.compile('[\u200b\u2060\ufeff\ufffc]')
_UNITS = re.compile(r"[\u3400-\u9fff]|[A-Za-z0-9]+(?:[.\-_'][A-Za-z0-9]+)*")
_COLLAPSE_UNITS = re.compile(r"[\u3400-\u9fff]|[0-9]|[A-Za-z]+(?:['\-_][A-Za-z]+)*")
_DIGITS = '零一二三四五六七八九'
_VERSION = re.compile(rf'(?<=[A-Za-z]) *([{_DIGITS}])点([{_DIGITS}])(?![{_DIGITS}十百刻分秒])')
_CHAT_APPS = {'wechat', 'weixin', 'qq', 'tim', 'feishu', 'lark', 'dingtalk',
              'telegram', 'discord', 'slack', 'whatsapp', 'signal', '微信', '飞书', '钉钉',
              'com.tencent.mm', 'com.tencent.mobileqq', 'com.tencent.tim', 'com.ss.android.lark',
              'com.alibaba.android.rimet', 'org.telegram.messenger', 'com.discord', 'com.slack',
              'com.whatsapp', 'org.thoughtcrime.securesms'}


def visible(text: str) -> str:
    return _INVISIBLE.sub('', text).strip()


def units(text: str) -> int:
    return len(_UNITS.findall(text))


def _collapse_units(text: str) -> int:
    return len(_COLLAPSE_UNITS.findall(text))


def collapsed(spoken: str, polished: str) -> bool:
    original = _collapse_units(spoken)
    return original >= 8 and 2 * _collapse_units(polished) < original


def spoken_versions_to_digits(text: str) -> str:
    def normalize(match):
        return f' {_DIGITS.index(match[1])}.{_DIGITS.index(match[2])}'
    return _VERSION.sub(normalize, text)


def is_chat_app(app_name: str) -> bool:
    executable = re.split(r'[/\\]', app_name.strip().casefold())[-1].removesuffix('.exe')
    return executable in _CHAT_APPS


def apply_punctuation_style(text: str, style: str, app_name: str = '') -> str:
    if style == 'casual' or (style == 'auto' and is_chat_app(app_name)):
        return text.removesuffix('。')
    return text
