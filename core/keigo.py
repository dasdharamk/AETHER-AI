"""Resolve the actor before comparing respectful and humble verb forms."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Verb:
    dictionary: str
    stem: str
    past: str
    connective: str
    directive: str = ""

    def forms(self):
        return {
            "present": self.stem + "ます",
            "past": self.stem + "ました",
            "negative": self.stem + "ません",
            "past_negative": self.stem + "ませんでした",
            "plain": self.dictionary,
            "plain_past": self.past,
            "request": (self.directive or self.connective) + "ください",
            "request_question": (self.directive or self.connective) + "いただけます",
            "negative_request_question": (self.directive or self.connective) + "いただけません",
        }


VIEW = Verb("ご覧になる", "ご覧になり", "ご覧になった", "ご覧になって", "ご覧")
SAY = Verb("おっしゃる", "おっしゃい", "おっしゃった", "おっしゃって")
VISIT = Verb("お越しになる", "お越しになり", "お越しになった", "お越しになって", "お越し")
BE = Verb("いらっしゃる", "いらっしゃい", "いらっしゃった", "いらっしゃって")
DINE = Verb("召し上がる", "召し上がり", "召し上がった", "召し上がって")
HEAR = Verb("お聞きになる", "お聞きになり", "お聞きになった", "お聞きになって", "お聞き")
ASK = Verb("お尋ねになる", "お尋ねになり", "お尋ねになった", "お尋ねになって", "お尋ね")
DO = Verb("なさる", "なさい", "なさった", "なさって")
KNOW = {
    "present": "ご存じです", "past": "ご存じでした", "negative": "ご存じではありません",
    "past_negative": "ご存じではありませんでした", "plain": "ご存じだ", "plain_past": "ご存じだった",
}

SEE = Verb("拝見する", "拝見し", "拝見した", "拝見して")
REPORT = Verb("申す", "申し", "申した", "申して")
GO = Verb("参る", "参り", "参った", "参って")
CALL_ON = Verb("伺う", "伺い", "伺った", "伺って")
RECEIVE = Verb("いただく", "いただき", "いただいた", "いただいて")
LISTEN = Verb("拝聴する", "拝聴し", "拝聴した", "拝聴して")
PERFORM = Verb("いたす", "いたし", "いたした", "いたして")
STAY = Verb("おる", "おり", "おった", "おって")
KNOW_HUMBLE = Verb("存じる", "存じ", "存じた", "存じて")

HUMBLE = {
    "view": (SEE, Verb("拝見いたす", "拝見いたし", "拝見いたした", "拝見いたして")),
    "say": (REPORT, Verb("申し上げる", "申し上げ", "申し上げた", "申し上げて")),
    "move": (GO, CALL_ON),
    "dine": (RECEIVE,),
    "hear": (LISTEN, Verb("お聞きする", "お聞きし", "お聞きした", "お聞きして")),
    "do": (PERFORM,),
    "be": (STAY,),
    "know": (KNOW_HUMBLE, Verb("存じ上げる", "存じ上げ", "存じ上げた", "存じ上げて")),
}
RESPECT = {
    "view": (VIEW,), "say": (SAY,), "move": (VISIT, Verb("おいでになる", "おいでになり", "おいでになった", "おいでになって")),
    "be": (BE,), "dine": (DINE,), "hear": (HEAR, ASK), "do": (DO,),
}
SELF_FORMS = {
    "view": SEE, "say": REPORT, "move": CALL_ON, "be": STAY, "dine": RECEIVE,
    "hear": HUMBLE["hear"][1], "do": PERFORM, "know": KNOW_HUMBLE,
}
OTHER_FORMS = {
    "view": VIEW, "say": SAY, "move": VISIT, "be": BE, "dine": DINE,
    "hear": HEAR, "do": DO,
}

PHONE = "business.telephone.take-message"
CUSTOMER = "keigo.register.customer"
SELF = "keigo.register.self"
INTERNAL = "keigo.relationships.internal"
EXTERNAL = "keigo.relationships.external"
OUTSIDE = {PHONE, CUSTOMER, SELF, EXTERNAL, "business.attendance.reschedule"}
TITLE = r"部長|課長|社長|上司"
PERSON = rf"(?:私(?:ども|たち)?|わたし(?:ども|たち)?|当方|我々|(?:弊社|当社|うちの会社)(?:の[一-龯々ァ-ヶ]{{1,14}})?|(?:御社|貴社|先方)の[一-龯々ァ-ヶ]{{1,14}}|お客様|お客さま|そちら(?:の方)?|[一-龯々]{{0,8}}(?:{TITLE}|様|先生|さん)|森|担当者|同行者|彼女|彼)"
SUBJECT = re.compile(rf"(?P<person>{PERSON})(?:が|は)(?!ら|ず)")
VOCATIVE = re.compile(rf"^\s*(?P<person>{PERSON})\s*[、,]\s*")
EMBEDDED = re.compile(r"たら|なら|たので|た後|たとき|た時|た際|てから|と言|と思|と聞|と申|として|だけでなく")
REPORTED = re.compile(r"(?:た|る|ない|ます|です)と\s*$")
TIME_TOPIC = re.compile(r"\s*(?:昨日|今日|本日|先日|明日|先ほど|今朝|来週|先週|明後日)?\s*$")
DESTINATION = re.compile(r"(?:御社|貴社|弊社|当社|本社|支店|営業所|会議室|受付|オフィス|事務所|工場|会場|訪問先|こちら|そちら)(?:まで|へ|に)(?!は[い])")
PRESENCE = re.compile(r"席(?:に|を外)|在席|滞在|留守|ずっと|まだ|すでに|いつも")
FOOD = re.compile(r"お茶|紅茶|緑茶|コーヒー|飲み物|水|ランチ|昼食|食事|弁当|料理|お菓子|デザート|ケーキ|試食|サンドイッチ")
ASKING = re.compile(r"(?:について|(?:名前|理由|予定|ご都合|意見|質問|連絡先|電話番号|納期|日程|価格|住所)を)")
SELF_PREFIX = ("私", "わたし", "当方", "我々", "弊社", "当社", "うちの会社")
OTHER_PREFIX = ("お客", "御社の", "貴社の", "先方の", "そちら")
QUESTION_END = r"(?:か|でしょうか|のですか|のか|ね|よ)?"
CLAUSE_END = rf"(?={QUESTION_END}\s*(?:[。！？!?、,\n]|$))"


def _lookup(groups, side):
    return {
        text: (side, meaning, form)
        for meaning, verbs in groups.items() for verb in verbs for form, text in verb.forms().items()
    }


LEXICON = _lookup(HUMBLE, "own") | _lookup(RESPECT, "other")
for text, form in (("存じています", "present"), ("存じております", "present"), ("存じておりました", "past")):
    LEXICON[text] = "own", "know", form
for form, text in KNOW.items():
    LEXICON[text] = "other", "know", form
    LEXICON[text.replace("ご存じ", "ご存知")] = "other", "know", form
for text, value in tuple(LEXICON.items()):
    if "ください" in text:
        LEXICON[text.replace("ください", "下さい")] = value
    if "いただけ" in text:
        LEXICON[text.replace("いただけ", "頂け")] = value
PREDICATE = re.compile(
    "(?:" + "|".join(map(re.escape, sorted(LEXICON, key=len, reverse=True))) + ")" + CLAUSE_END
)


REASONS = {
    "other": (
        "Use respectful language for the customer's action. The original form humbles the speaker’s side.",
        "お客様の動作には尊敬語を使います。元の表現は自分側の動作をへりくだって言う形です。",
        "ग्राहकको कार्यका लागि आदरसूचक रूप प्रयोग गर्नुहोस्। मूल अभिव्यक्तिले आफ्नै पक्षको कार्यलाई नम्र बनाउँछ।",
    ),
    "manager": (
        "Use respectful language for your manager’s action when speaking within your company.",
        "社内では、部長の動作に尊敬語を使います。",
        "कम्पनीभित्र हाकिमको कार्य बताउँदा आदरसूचक क्रिया प्रयोग गर्नुहोस्।",
    ),
    "request": (
        "The listener performs the action. The original verb is humble, so use a respectful request for the listener’s action.",
        "依頼された動作をするのは相手です。元の動詞は謙譲語なので、相手の動作には尊敬語の依頼表現を使います。",
        "यो अनुरोधको काम सुन्ने व्यक्तिले गर्नुहुन्छ। मूल क्रिया नम्र रूप (謙譲語) हो, त्यसैले उहाँको कार्यका लागि आदरसूचक अनुरोध प्रयोग गर्नुहोस्।",
    ),
    "own": (
        "The actor belongs to the speaker’s side. Use the corresponding humble or polite form.",
        "動作をするのは自分側の人なので、対応する謙譲語・丁重語を使います。",
        "काम गर्ने व्यक्ति आफ्नै पक्षको हो। त्यसैले मिल्दो नम्र वा विनम्र रूप प्रयोग गर्नुहोस्।",
    ),
    "visit": (
        "Use the humble verb 伺います for your own visit to a client.",
        "自分が取引先を訪問するときは、謙譲語の「伺います」を使います。",
        "आफू ग्राहककहाँ जाने कुरा बताउँदा नम्र रूप 「伺います」 प्रयोग गर्नुहोस्।",
    ),
    "company_visit": (
        "Mori belongs to your company here. Use 伺います when describing that visit to a client.",
        "取引先に自社の森の訪問を伝える場面なので、謙譲語の「伺います」を使います。",
        "ग्राहकलाई आफ्नै कम्पनीका मोरीको भ्रमणबारे बताउँदा नम्र रूप 「伺います」 प्रयोग गर्नुहोस्।",
    ),
}
CLARIFY_ACTOR = "その動作をするのは、ご自身（または自社の方）ですか。それともお相手の方ですか。"


def _side(person, skill):
    if person.startswith(SELF_PREFIX):
        return "own"
    if person.startswith(OTHER_PREFIX) or person.endswith(("様", "先生")) and not person.startswith("森"):
        return "other"
    if skill == INTERNAL and person.endswith(("部長", "課長", "社長", "上司")):
        return "manager"
    if skill in (PHONE, EXTERNAL) and re.fullmatch(r"森(?:さん|様|部長|課長)?", person):
        return "own"
    return None


def _actor(prefix, skill, request):
    # Search from the most recent clause boundary, so an earlier topic cannot
    # supply the subject for a new sentence or a separate reported clause.
    clause = re.split(r"[。！？!?\n]", prefix)[-1]
    parts = re.split(r"[、,]", clause)
    local = parts[-1]
    subjects = list(SUBJECT.finditer(local))
    if subjects:
        subject = subjects[-1]
        remainder = local[subject.end():]
        if not EMBEDDED.search(remainder) and not REPORTED.search(remainder):
            return _side(subject["person"], skill), local, True
    if not subjects and len(parts) > 1:
        topic = SUBJECT.match(parts[-2].lstrip())
        if topic and TIME_TOPIC.fullmatch(topic.string[topic.end():]):
            return _side(topic["person"], skill), local, True
    if request:
        vocative = VOCATIVE.match(clause)
        if vocative:
            return _side(vocative["person"], skill), local, True
        if skill in OUTSIDE or skill.startswith("interview."):
            return "other", local, False
    return None, local, False


def _meaning(meaning, side, original, context, skill):
    if meaning == "dine" and side == "own" and not FOOD.search(context):
        return None  # いただく can also mean receiving an item or favor.
    if meaning == "know" and context.rstrip().endswith("と"):
        return None  # 存じる can express an opinion, not knowledge of a fact.
    if meaning == "move" and original.startswith("伺"):
        if REPORTED.search(context):
            return None  # 〜と伺う reports what the speaker heard.
        if ASKING.search(context):
            return "ask"
        if not DESTINATION.search(context) and skill not in (INTERNAL, SELF, EXTERNAL):
            return None
    if meaning == "be" and side == "other" and original.startswith("いらっしゃ"):
        if PRESENCE.search(context):
            return "be"
        if re.search(r"(?:へ|まで)\s*$", context) or skill in (SELF, EXTERNAL) and DESTINATION.search(context):
            return "move"
        if skill == SELF and re.search(r"[0-9０-９一二三四五六七八九十]+(?:時|分)", context):
            return "move"
    return meaning


def register_checks(skill, text):
    """Return corrections and whether to clarify an unresolved actor."""
    edits = []
    needs_actor = False
    preceding = 0
    for match in PREDICATE.finditer(text):
        original = match.group()
        side, meaning, form = LEXICON[original]
        request = form.startswith(("request", "negative_request"))
        actor, context, explicit = _actor(text[preceding:match.start()], skill, request)
        preceding = match.end()
        meaning = _meaning(meaning, side, original, context, skill)
        if meaning is None:
            continue
        if actor is None or (request and actor == "own"):
            needs_actor |= explicit or (skill == CUSTOMER and side == "own" and meaning == "view"
                                         or skill == EXTERNAL and side == "other" and meaning in ("move", "be"))
            continue
        if (actor == "own") == (side == "own"):
            continue
        if actor == "own":
            forms = SELF_FORMS[meaning].forms()
            reason = ("company_visit" if skill == EXTERNAL else "visit" if skill == SELF else "own") if meaning == "move" else "own"
        else:
            # Inside the company, いらっしゃる works for a manager arriving.
            # A call at a client location is distinct from asking a question.
            verb = ASK if meaning == "ask" else BE if meaning == "move" and actor == "manager" else OTHER_FORMS.get(meaning)
            forms = verb.forms() if verb else KNOW
            reason = "request" if request else actor
        replacement = forms.get(form)
        if replacement and replacement != original:
            edits.append((match.span(), replacement, REASONS[reason]))
    return edits, needs_actor
