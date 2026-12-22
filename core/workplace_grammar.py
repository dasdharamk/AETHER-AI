"""Verified local grammar and register patterns for workplace practice."""

import re
from dataclasses import dataclass

from core.japanese_grammar import correction as general_correction, tense_corrections
from core.keigo import register_checks
from core.workplace import PHONE


@dataclass(frozen=True)
class Correction:
    start: int
    end: int
    replacement: str
    reason: str
    category: str = "grammar"
    changes_objective: bool = False


@dataclass(frozen=True)
class Rule:
    pattern: str
    replacement: str | None
    reasons: tuple[str, str, str]
    category: str = "grammar"
    changes_objective: bool = False


ENDING = r"(?=\s*(?:[。！？!?]|$))"
QUOTED = re.compile(r"「[^」]*」|『[^』]*』|“[^”]*”|\"[^\"]*\"")

POLITE_REASON = (
    "The ます ending already makes the verb polite. Remove the extra です and keep any question particle.",
    "「ます」で動詞はすでに丁寧形なので、「です」を重ねません。疑問の「か」はそのまま残します。",
    "「ます」 ले क्रियालाई पहिल्यै विनम्र बनाउँछ। थपिएको 「です」 हटाउनुहोस् र प्रश्नको 「か」 यथावत् राख्नुहोस्।",
)
TE_REASON = (
    "Use the verb’s て-form before ください or いただく. The て-form depends on the verb ending.",
    "「ください」「いただく」の前は動詞のて形です。動詞の語尾によってて形が変わります。",
    "「ください」 वा 「いただく」 अघि क्रियाको て-रूप प्रयोग गर्नुहोस्। यो रूप क्रियाको अन्त्यअनुसार बदलिन्छ।",
)
RECIPIENT_REASON = (
    "Mark the recipient with に and the thing you send or report with を.",
    "送付・報告の相手には「に」、送付・報告する物や内容には「を」を使います。",
    "पठाउने वा जानकारी दिने व्यक्तिसँग 「に」 र पठाइने वस्तु वा जानकारीसँग 「を」 प्रयोग गर्नुहोस्।",
)
RESPECT_REASON = (
    "Use one respectful form for the action. This verb already expresses respect.",
    "この動詞自体が尊敬語なので、同じ動作に尊敬の形を重ねる必要はありません。",
    "यो क्रिया आफैँ आदरसूचक छ। एउटै कार्यमा अर्को आदरसूचक रूप नथप्नुहोस्।",
)

GRAMMAR = (
    Rule(r"(?P<target>ませんでしたです|ましたです|ませんです|ますです)(?=(?:か|ね|よ|が|ので|けれど|けど){0,2}(?:\s*[。！？!?、,]|$))",
         None, POLITE_REASON),
    Rule(r"ですです(?=(?:か|ね|よ)?(?:\s*[。！？!?、,]|$))", "です",
         ("Use one です after a noun or adjective.", "名詞や形容詞の後の「です」は一つです。",
          "नाम वा विशेषणपछि एउटा मात्र 「です」 प्रयोग गर्नुहोस्।")),
    Rule(r"(?P<target>いただくます|伺うます|参るます|申すます|いたすます|くださるます)(?!る)",
         None,
         ("Attach ます to the verb’s polite stem. These verbs change their final syllable before ます.",
          "「ます」は動詞の連用形に付きます。ここでは動詞の語尾を変えてから「ます」を付けます。",
          "「ます」 जोड्नुअघि क्रियाको अन्तिम अक्षर बदलेर विनम्र आधार रूप बनाउनुहोस्।")),
    Rule(r"(?P<target>読むて|読みて|書くて|書きて|待つて|待ちて|送るて|送りて|行くて|行きて|確認するて|確認する)(?=\s*(?:ください|下さい|いただ|頂))",
         None, TE_REASON),
    Rule(r"をを(?=(?:ご?確認|送付|提出|共有|拝見|お願い|添付))", "を",
         ("Use one を to mark the object of this verb.", "この動詞の目的語を示す「を」は一つです。",
          "यस क्रियाको कर्म जनाउन एउटा 「を」 प्रयोग गर्नुहोस्।")),
    Rule(r"にに(?=(?:送|提出|連絡|報告|到着|出社|伺))", "に",
         ("Use one に before the verb to mark the recipient, destination, or time.",
          "相手・行き先・時刻を示す「に」を重ねません。",
          "प्राप्तकर्ता, गन्तव्य वा समय जनाउन 「に」 एक पटक प्रयोग गर्नुहोस्।")),
    Rule(r"(?:会議室|事務所|オフィス)(?P<target>に)(?=(?:会議|打ち合わせ|面談|研修)を(?:行|おこな|開|実施|し))", "で",
         ("Mark where a meeting or event takes place with で.", "会議などを行う場所は「で」で示します。",
          "बैठक वा कार्यक्रम हुने ठाउँ जनाउन 「で」 प्रयोग गर्नुहोस्।")),
    Rule(r"(?:部長|課長|上司|お客様)(?P<target>を)(?=(?:資料|書類|報告書|見積書|結果)を(?:お?送|提出|共有|報告))", "に", RECIPIENT_REASON),
    Rule(r"(?P<target>ためのため|のでので)(?=[、,]|本日|明日|遅|欠勤|休)", None,
         ("One cause marker is enough before giving the result.", "理由を示す表現は一つで十分です。",
          "परिणाम बताउनुअघि कारण जनाउने एउटा अभिव्यक्ति पर्याप्त हुन्छ।")),
    Rule(r"(?P<target>おっしゃられます|ご覧になられます|お越しになられます|お召し上がりになられます)(?=か|ね|よ|[。！？!?、,]|$)",
         None, RESPECT_REASON, "register"),
)

FORMS = {
    "いただくます": "いただきます", "伺うます": "伺います", "参るます": "参ります",
    "申すます": "申します", "いたすます": "いたします", "くださるます": "くださいます",
    "読むて": "読んで", "読みて": "読んで", "書くて": "書いて", "書きて": "書いて",
    "待つて": "待って", "待ちて": "待って", "送るて": "送って", "送りて": "送って",
    "行くて": "行って", "行きて": "行って", "確認するて": "確認して", "確認する": "確認して",
    "ためのため": "ため", "のでので": "ので",
    "おっしゃられます": "おっしゃいます", "ご覧になられます": "ご覧になります",
    "お越しになられます": "お越しになります", "お召し上がりになられます": "召し上がります",
}

UCHI_PHONE = (
    "To an outside caller, refer to your own colleague by surname without a title.",
    "社外の相手には、自社の人を役職や敬称を付けずに名字で呼びます。",
    "बाहिरी व्यक्तिसँग कुरा गर्दा आफ्नै कम्पनीका सहकर्मीको थरपछि पद वा आदरसूचक शब्द नलगाउनुहोस्。",
)
UCHI_CLIENT = (
    "Use the surname alone for someone from your company when speaking to a client.",
    "取引先には、自社の人を役職や敬称を付けずに名字で呼びます。",
    "ग्राहकसँग कुरा गर्दा आफ्नै कम्पनीका व्यक्तिको थर मात्र प्रयोग गर्नुहोस्।",
)
FINISHED = (
    "Use the polite past ending ました when reporting the completed task.",
    "作業の完了を丁寧に報告するには、過去の丁寧形「ました」を使います。",
    "काम सकिएको कुरा विनम्र रूपमा बताउँदा भूतकालको 「ました」 रूप प्रयोग गर्नुहोस्।",
)


def register(pattern, replacement, reasons):
    return Rule(pattern, replacement, reasons, "register", True)


MORI = r"(?<!御社の)(?<!貴社の)(?<!先方の)(?<![一-龯々])森"
TITLE = rf"(?P<target>{MORI}(?:部長(?:さん|様)?|課長|さん|様))(?=は|が|に|から|の)"
OWN_TITLE = r"(?<=(?:弊社|当社)の)(?P<target>(?P<name>[一-龯々]{1,8}?)(?:部長|課長|社長|さん|様))(?=は|が|に|から|の)"
CONTEXT = {
    PHONE: (register(TITLE, "森", UCHI_PHONE), register(OWN_TITLE, r"\g<name>", UCHI_PHONE)),
    "keigo.relationships.external": (register(TITLE, "森", UCHI_CLIENT), register(OWN_TITLE, r"\g<name>", UCHI_CLIENT)),
    "keigo.register.self": (
        Rule(r"(?:御社|貴社)(?P<target>を)(?=伺(?:います|いたい|う予定))", "に",
             ("In this visit scenario, に marks the destination of 伺う.",
              "訪問を表す「伺う」では、訪問先に「に」を使います。",
              "भ्रमण जनाउने 「伺う」 मा जाने ठाउँसँग 「に」 प्रयोग गर्नुहोस्।")),
    ),
    "keigo.register.polite": tuple(
        Rule(plain + ENDING, polite, FINISHED, changes_objective=True)
        for plain, polite in (
            ("終わった", "終わりました"), ("済んだ", "済みました"), ("完了した", "完了しました"),
            ("確認した", "確認しました"), ("提出した", "提出しました"), ("送付した", "送付しました"),
        )
    ),
}

INTERVIEW_RULES = (
    Rule(r"(?:御社|貴社)(?:に|へ)(?P<target>入学)(?=し|する|でき|いた)", "入社",
         ("Use 入社 for joining a company. 入学 means entering a school.",
          "会社に入る場合は「入社」を使います。「入学」は学校に入ることです。",
          "कम्पनीमा प्रवेश गर्दा 「入社」 प्रयोग गर्नुहोस्। 「入学」 विद्यालयमा भर्ना हुने शब्द हो।"),
         "vocabulary"),
    Rule(r"(?:御社|貴社)の(?:方針|理念|取り組み|事業)(?P<target>で)(?=共感し|共感いたし)", "に",
         ("Use に with 共感する to identify what you empathize with or agree with.",
          "共感する対象には助詞「に」を使います。",
          "सहमति वा सहानुभूति जनाउने विषयसँग 「に」 प्रयोग गर्नुहोस्।")),
    Rule(r"働きさせて(?=いただ|頂)", "働かせて",
         ("The causative of 働く is 働かせる. Use 働かせて before いただく.",
          "「働く」の使役形は「働かせる」です。「いただく」の前では「働かせて」となります。",
          "「働く」 को प्रेरणार्थक रूप 「働かせる」 हो। 「いただく」 अघि 「働かせて」 प्रयोग गर्नुहोस्।")),
)


def analyze(skill, text, language):
    """Return independent edits and whether the actor needs clarification."""
    quoted = tuple(match.span() for match in QUOTED.finditer(text))
    edits = []
    index = ("en", "ja", "ne").index(language)

    def add(span, replacement, reason, category="grammar", changes_objective=False):
        start, end = span
        occupied = (*quoted, *((edit.start, edit.end) for edit in edits))
        if any(start < right and left < end for left, right in occupied):
            return
        edits.append(Correction(start, end, replacement, reason, category, changes_objective))

    unquoted = QUOTED.sub(lambda match: "。" * len(match.group()), text)
    register_edits, clarify = register_checks(skill, unquoted)
    for span, replacement, reasons in register_edits:
        add(span, replacement, reasons[index], "register", True)

    context = INTERVIEW_RULES if skill.startswith("interview.") else CONTEXT.get(skill, ())
    for rule in (*context, *GRAMMAR):
        for match in re.finditer(rule.pattern, text):
            start, end = match.span("target" if "target" in match.groupdict() else 0)
            replacement = rule.replacement
            if replacement is None:
                original = text[start:end]
                replacement = FORMS.get(original, original.removesuffix("です"))
            else:
                replacement = match.expand(replacement)
            add((start, end), replacement, rule.reasons[index], rule.category, rule.changes_objective)

    for span, replacement, reason in tense_corrections(text, language):
        add(span, replacement, reason)

    for clause in re.finditer(r"[^。！？!?\n]+[。！？!?]?", text):
        result = general_correction(clause.group(), language, include_tense=False)
        if result:
            (start, end), replacement, reason = result
            add((clause.start() + start, clause.start() + end), replacement, reason)

    return tuple(sorted(edits, key=lambda edit: edit.start)), clarify


def apply_corrections(text, edits):
    for edit in reversed(sorted(edits, key=lambda item: item.start)):
        text = text[:edit.start] + edit.replacement + text[edit.end:]
    return text
