"""Evidence checks for the two authored Academy conversation objectives."""

import re
import unicodedata
from dataclasses import dataclass


SCHEDULING_SKILL = "ja.n3.shared-plans.offer-alternative"
POLICY_SKILL = "ja.n1.argument-inference.acknowledge-and-qualify"
DAY = r"(?:[月火水木金土日]曜(?:日)?|明後日|あさって|明日|今日|来週|今週)"
NUMBER = r"(?:[0-9]{1,2}|[一二三四五六七八九]?十[一二三四五六七八九]?|[〇零一二三四五六七八九])"
TIME = re.compile(
    rf"(?P<day>{DAY})?(?:の|、|,|\s)*"
    rf"(?:(?P<period>午前中?|午後|朝|昼|夕方|夜)?(?:の)?"
    rf"(?P<clock>{NUMBER}(?:時(?:半|{NUMBER}分)?|:[0-5][0-9]))"
    rf"|(?P<part>午前中?|午後|朝|昼|夕方|夜))|(?P<day_only>{DAY})"
)
NEGATIVE = re.compile(
    r"都合が?(?:悪|つか|合わ|よくな|良くな)|無理|難し|厳し|だめ|ダメ|"
    r"(?:でき|出来|行け|会え|空いてい|空いて|大丈夫じゃ|大丈夫では|"
    r"よく|良く|なり|間に合わ|都合がよく|都合が良く)(?:ない|ません|なく)|"
    r"(?:予定|用事|仕事|授業|バイト)が?(?:あ(?:る|り(?!ません))|入って(?!いません|いない))|"
    r"以外|を除|は避け|ではなく|じゃなく"
)
PROPOSAL = re.compile(
    r"どう(?:です|でしょう|かな|[?？]|$)|いかが|よろしい|いい(?:です|でしょう|かな|[?？]|$)|"
    r"大丈夫|都合が?(?:いい|良い)|(?:勉強)?できます|できる|行け(?:る|ます)|"
    r"会え(?:る|ます)|空いて(?:いる|います|る)|空(?:きます|いてます)|"
    r"に(?:し(?:ましょう|ませんか|たい)|お願い|変更)|にしない(?:[?？]|$)|"
    r"(?:予定|用事)が?(?:ありません|ない)|"
    r"^(?:なら|で)[。!?]?$"
)
DOUBLE_NEGATIVE = re.compile(r"(?:無理|だめ|ダメ)(?:で|じゃ)は?(?:ない|ありません)|都合が悪く(?:ない|ありません)")
REFERENCE = re.compile(r"その(?:時間|日)|それで")
CLAUSE_END = re.compile(r"[。！？!?；;\n]")
REPORTED = re.compile(r"[」』]|と(?:言|聞)|(?:か|どうか)(?:分から|わから)|かもしれ")
COORDINATOR = re.compile(r"^[もとやか]?[、,\s]*$")
KANJI_DIGITS = str.maketrans("〇零一二三四五六七八九", "00123456789")


def _number(match):
    text = match.group().translate(KANJI_DIGITS)
    if "十" in text:
        tens, units = text.split("十", 1)
        return str(int(tens or "1") * 10 + int(units or "0"))
    return text


@dataclass(frozen=True)
class Slot:
    day: str
    period: str
    clock: str

    def overlaps(self, other):
        return all(not a or not b or a == b for a, b in zip(
            (self.day, self.period, self.clock), (other.day, other.period, other.clock)
        ))


def _slot(match, context=None):
    day = match["day"] or match["day_only"] or ""
    day = day.removesuffix("日") if day.endswith("曜日") else day
    period = match["period"] or match["part"] or ""
    period = {"午前中": "午前", "朝": "午前", "夕方": "午後", "夜": "午後"}.get(period, period)
    clock = match["clock"] or ""
    if clock:
        hours, _, minutes = re.sub(NUMBER, _number, clock).replace("半", "30分").replace("時", ":").partition(":")
        hour = int(hours)
        if 12 < hour <= 23:
            period, hour = "午後", hour - 12
        clock = f"{hour}:{int(minutes.rstrip('分') or '0'):02}"
    if not day and context and (clock or period):
        day = context.day
    return Slot(day, period, clock)


@dataclass(frozen=True)
class SchedulingAssessment:
    proposed: str = ""
    rejected: tuple[str, ...] = ()
    needs_clock: bool = False
    confirmed: str = ""

    @property
    def complete(self):
        return bool(self.proposed)

    def dialogue(self):
        if self.proposed:
            reply = f"{self.proposed}を提案してくれたんですね。"
            question = "何時に会いましょうか。" if self.needs_clock else "どこで会いましょうか。"
        elif self.confirmed:
            reply = f"{self.confirmed}で大丈夫なんですね。"
            question = "どこで会いましょうか。"
        elif self.rejected:
            reply = "都合が合わないんですね。"
            question = "代わりに、いつなら都合がいいですか。"
        else:
            reply = "予定を調整しましょう。"
            question = "別の曜日や時間を提案してくれますか。"
        return reply, question


def assess_scheduling(prompt, text, history=()):
    """Scope availability to nearby time mentions and only credit a distinct proposal."""
    opening = prompt.split("\n", 1)[0]
    initial_matches = list(TIME.finditer(opening))
    initial = _slot(initial_matches[-1], _slot(initial_matches[0])) if initial_matches else None
    blocked = [initial] if initial else []
    context = initial
    previous_proposal = None
    outcome = SchedulingAssessment()
    for utterance in (*history, text):
        utterance = unicodedata.normalize("NFKC", utterance)
        proposed = []
        rejected = []
        coordinated = []
        mentions = list(TIME.finditer(utterance))
        if not mentions and previous_proposal and REFERENCE.search(utterance):
            slot, label = previous_proposal
            availability = DOUBLE_NEGATIVE.sub("大丈夫", utterance)
            if NEGATIVE.search(availability) or "やめ" in availability:
                blocked.append(slot)
                outcome = SchedulingAssessment(rejected=(label,))
            elif PROPOSAL.search(availability) and not any(item.overlaps(slot) for item in blocked):
                outcome = SchedulingAssessment(confirmed=label)
            else:
                outcome = SchedulingAssessment()
            continue
        for index, match in enumerate(mentions):
            end = mentions[index + 1].start() if index + 1 < len(mentions) else len(utterance)
            tail = utterance[match.end():end]
            punctuation = CLAUSE_END.search(tail)
            clause = tail[:punctuation.end()] if punctuation else tail
            slot = _slot(match, context)
            label = match.group().strip(" 、,")
            if index + 1 < len(mentions) and tail.strip() and COORDINATOR.fullmatch(tail):
                coordinated.append((slot, label))
                context = slot
                continue
            group = [*coordinated, (slot, label)]
            coordinated.clear()
            availability = DOUBLE_NEGATIVE.sub("大丈夫", clause)
            if NEGATIVE.search(availability):
                blocked.extend(item for item, _ in group)
                rejected.extend(name for _, name in group)
                context = slot
            elif PROPOSAL.search(availability.strip()) and not REPORTED.search(tail):
                # An explicit revision can reopen a previously rejected slot.
                if re.search(r"やっぱり|やはり|予定がなくな", utterance) and not rejected:
                    blocked = [item for item in blocked if not item.overlaps(slot) or item == initial]
                proposed.extend(group)
                context = slot
            elif match["day"] or match["day_only"]:
                context = slot
        viable = [(slot, label) for slot, label in proposed
                  if not any(item.overlaps(slot) for item in blocked)]
        if viable:
            slot, label = viable[-1]
            previous_proposal = slot, label
            outcome = SchedulingAssessment(label, tuple(rejected), not slot.clock and not slot.period)
        else:
            outcome = SchedulingAssessment(rejected=tuple(rejected))
    return outcome


def meets_policy_objective(text):
    """Recognize explicit benefit, contrast, reason, and a reservation alternative."""
    parts = re.split(r"が[、,]|けれど|けど|ただ|一方|ものの|反面", text, maxsplit=1)
    if len(parts) != 2:
        return False
    benefit, qualification = parts
    return bool(
        re.search(r"利点|メリット|効率|便利|待ち時間|早く|スムーズ", benefit)
        and not re.search(r"利点はない|便利ではない|減らない|減りません", benefit)
        and re.search(r"ため|ので|から[、,]|[人方][もが]いる", qualification)
        and re.search(r"電話|窓口|対面|来館|直接|紙|郵送|別の方法", qualification)
        and re.search(r"残|受け付け|選べ|併用|用意|可能に|利用でき", qualification)
        and not re.search(r"残さな[いく]|残す必要(?:は|が)ない|廃止すべき|不要", qualification)
    )
