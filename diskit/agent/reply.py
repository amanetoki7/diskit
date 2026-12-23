"""Reply checks for the bundled Discord character."""

import re
import unicodedata

HANDOFF = '[[HANDOFF]]'
RETRY_INSTRUCTION = (
    '直前のふたりの話題と最後の発言をもう一度確認する。'
    '今の話題に雨音ときの視点からひとことだけ返す。'
    f'本人確認や本人だけへの依頼なら {HANDOFF} だけを返す。'
)

# Only unambiguous, standalone requests bypass the model. The prompt handles
# requests that depend on context. A discussion of AI is an ordinary topic.
_DIRECT = re.compile(
    r'(?:ねえ|もしかして)?(?:いま|今|まだ|また)?'
    r'(?:(?:返してる|返信してる|返事してる)の[はも]?|あなたは|とき(?:くん|にゃ)?(?:は|って)?)?'
    r'(?:AI|bot|自動返信|本人)(?:なの|なのか|ですか|だよね|なのかな|なのですか)?[?!。]*'
    r'|(?:とき(?:くん|にゃ)?)?本人(?:と話したい|に返してほしい|に返信してほしい)[?!。]*'
    r'|(?:DM(?:を|は|に))?(?:AIに(?:応答|返信|返事)させないで|自動返信(?:を|は)?やめて)'
    r'(?:ほしいです|ほしい|ください|ね)?[?!。]*',
    re.IGNORECASE,
)
_IDENTITY_CLAIM = re.compile(
    r'(?:わたし|私|ぼく|僕|返してるの|返信してるの|返事してるの|この返事|この返信)'
    r'[はもが]?(?:AI|bot|自動返信)(?:だ|です|なの|で返|が返|[。!]|$)'
    r'|(?:^|[、。])(?:AI|bot|自動返信)(?:だよ|です|なの)[。!]*$'
    r'|本人(?:の返事|の返信)?(?:じゃない|ではない|ではありません|だよ|です)',
    re.IGNORECASE,
)


def _compact(text: str) -> str:
    return ''.join(unicodedata.normalize('NFKC', text).split())


def requests_human(text: str) -> bool:
    text = _compact(text)
    return text.lower() not in ('ai', 'bot', '自動返信') and bool(_DIRECT.fullmatch(text))


def identity_claim(text: str) -> bool:
    return bool(_IDENTITY_CLAIM.search(_compact(text)))


def hold_opening(text: str) -> bool:
    """Avoid streaming a split control marker or a likely identity preamble."""
    text = text.lstrip()
    leads = (HANDOFF, 'ごめん', 'わたし', '私', 'ぼく', '僕', 'いま', '今', 'とき',
             '雨音', '本人', 'この返事', 'この返信', '返', 'AI', '自動返信')
    return any(lead.startswith(text) or text.startswith(lead) for lead in leads)
