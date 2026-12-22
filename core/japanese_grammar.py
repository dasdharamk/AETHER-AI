"""Conservative Japanese corrections for common constructions in typed practice."""

import re

# Exclude いい (irregular) and な-adjectives such as きれい and 嫌い.
_I_ADJECTIVES = (
    "面白", "おもしろ", "楽し", "たのし", "難し", "むずかし", "易し", "やさし",
    "美味し", "おいし", "暑", "寒", "暖か", "涼し", "忙し", "おそ", "遅", "高", "安", "長",
    "短", "大き", "小さ", "新し", "古", "強", "弱", "明る", "暗", "近", "遠",
)
_ADJECTIVE_PAST = re.compile(r"(?P<stem>" + "|".join(_I_ADJECTIVES) + r")いでした(?=\s*(?:[。！？!?]|$))")
_POLITE_STACK = re.compile(
    r"(?:来|見|食べ|飲み|行き|読み|買い|会い|聞き|し|帰り|待ち)?"
    r"(?:ました|ませんでした)です(?=\s*(?:[。！？!?]|$))"
)
_EVENT_LOCATION = re.compile(
    r"(?P<place>図書館|公園|学校|教室|映画館|食堂|家|カフェ|レストラン|駅|店)"
    r"(?P<particle>に)(?=(?:本|新聞|雑誌|映画|昼ごはん|昼食|夕食|ご飯|コーヒー|お茶)を"
    r"(?:読み|見|食べ|飲み)(?:ます|ました|ません|ませんでした)\s*(?:[。！？!?]|$))"
)
# Restrict this to familiar verb forms and predicates that take a nominalized
# clause. The same が can be a perfectly valid conjunction elsewhere.
_PLAIN_VERB = (
    r"飲む|読む|聞く|書く|描く|行く|歩く|働く|泳ぐ|話す|作る|撮る|走る|踊る|歌う|習う|使う|"
    r"遊ぶ|学ぶ|見る|食べる|寝る|起きる|教える|調べる|集める|する"
)
_NOMINALIZATION = re.compile(
    r"(?P<verb>" + _PLAIN_VERB + r")が(?=(?P<predicate>好き|嫌い|得意|苦手|でき(?:る|ます|ません|ました))"
    r"(?:です|でした|ではありません)?\s*(?:[。！？!?]|$))"
)
_NOMINALIZED = re.compile(r"(?:" + _PLAIN_VERB + r")(?:の|こと)が(?:好き|嫌い|得意|苦手|でき)")

_TIME_CLAUSE = re.compile(
    r"(?:(?:私|わたし|僕|弊社)(?:は|が)[、,]?\s*)?"
    r"(?:(?P<past>昨日|昨夜|昨晩|昨年|去年|先週|先月|以前)|"
    r"(?P<future>明日|明後日|来週|来月|来年)|(?P<current>現在|今も))"
    r"(?!から|まで|ごろ|の|以降|以前|以来|にな|ほど|中|年|日|週|月|朝|晩|夜|回|度|後)"
    r"(?:は|に)?[、,]?\s*(?P<body>(?:[^、,]|(?<=[A-Za-z0-9]),(?=\s*[A-Za-z0-9]))+)"
)
_TENSE_VERB = re.compile(
    r"(?P<stem>学び|習い|行き|読み|書き|買い|会い|聞き|帰り|待ち|働き|作り|使い|送り|"
    r"調べ|始め|終え|教え|言い|見|食べ|飲み|来|し|い)"
    r"(?P<ending>ませんでした|ました|ません|ます)\s*\.?\s*$"
)
_TENSE_CONTEXT = re.compile(
    r"「|」|『|』|毎(?:日|週|月|年|朝|晩)|いつも|普段|ときどき|今でも|引き続き|当時|当初|"
    r"現在|今は|今も|これから|今日|明日|明後日|来[週月年]|翌[日週月年]|昨[日年夜晩]|去年|先[週月]|"
    r"以前|予定|つもり|はず|もし|たら|なら|とき|時に|場合|前に|後に|てから|ので|ため|"
    r"と(?:言|聞|思|考|決|伝|約束|説明|報告|申)|という|"
    r"(?:した|だった|始めた|買った|受けた|行った|作った|見た|読んだ|使った|学んだ|届いた|書いた|習った|会った|来た)."
)
_QUOTED = re.compile(r"「[^」]*(?:」|$)|『[^』]*(?:』|$)|“[^”]*(?:”|$)|\"[^\"]*(?:\"|$)")
_TENSE_REASONS = {
    "past": {
        "en": "「{time}」 places this action in the past. Use the polite past form {form}.",
        "ja": "「{time}」は過去の時点を表すので、丁寧な過去形「{form}」を使います。",
        "ne": "「{time}」 ले काम विगतमा भएको देखाउँछ। त्यसैले विनम्र भूतकालको रूप 「{form}」 प्रयोग गर्नुहोस्।",
    },
    "future": {
        "en": "「{time}」 places this action in the future. Japanese uses the polite non-past form {form}.",
        "ja": "「{time}」は未来の時点を表すので、丁寧な非過去形「{form}」を使います。",
        "ne": "「{time}」 ले काम भविष्यमा हुने देखाउँछ। जापानीमा विनम्र अभूतकालीन रूप 「{form}」 प्रयोग गर्नुहोस्।",
    },
    "current": {
        "en": "「{time}」 describes an ongoing action or state now. Use the present form {form}.",
        "ja": "「{time}」は今続いている動作や状態を表すので、現在の形「{form}」を使います。",
        "ne": "「{time}」 ले अहिले जारी काम वा अवस्था जनाउँछ। वर्तमान रूप 「{form}」 प्रयोग गर्नुहोस्।",
    },
}


def tense_corrections(text, explanation):
    """Yield scoped edits for explicit time markers and sentence-final polite verbs."""
    quoted = tuple(match.span() for match in _QUOTED.finditer(text))
    for clause in re.finditer(r"[^。！？!?\r\n]+", text):
        if any(clause.start() < end and start < clause.end() for start, end in quoted):
            continue
        leading = len(clause.group()) - len(clause.group().lstrip())
        anchor = _TIME_CLAUSE.fullmatch(clause.group().lstrip())
        if not anchor:
            continue
        body = anchor["body"]
        verb = _TENSE_VERB.search(body)
        if verb is None:
            continue
        prefix = body[:verb.start()]
        if _TENSE_CONTEXT.search(prefix):
            continue
        tense = next(key for key in ("past", "future", "current") if anchor[key])
        ending = verb["ending"]
        if tense == "past":
            replacement = {"ます": "ました", "ません": "ませんでした"}.get(ending)
            if verb["stem"] == "い":  # Preserve past-time relative/ongoing uses of ～ている.
                continue
        else:
            replacement = {"ました": "ます", "ませんでした": "ません"}.get(ending)
            progressive = verb["stem"] == "い" and prefix.endswith(("て", "で"))
            if (tense == "current") != progressive:
                continue
        if replacement:
            start, end = verb.start(), verb.end("ending")
            offset = clause.start() + leading + anchor.start("body")
            form = verb["stem"] + replacement
            yield (offset + start, offset + end), form, _TENSE_REASONS[tense][explanation].format(
                time=anchor[tense], form=form,
            )


def unverified_temporal_edit(text, original, alternative):
    """Protect contextual tense and quotations from model-suggested tense changes."""
    def ending(value):
        match = re.search(r"(ませんでした|ました|ません|ます)(?:か)?[。！？!?.\s]*$", value)
        return match[1] in ("ませんでした", "ました") if match else None

    before, after = ending(original), ending(alternative)
    if before is None or after is None or before == after:
        return False
    if any(original in quote.group() for quote in _QUOTED.finditer(text)):
        return True
    return any(original in clause.group() and re.search(
        r"昨日|昨夜|昨年|去年|先週|先月|以前|明日|明後日|来週|来月|来年|現在|今|毎[日週月年]", clause.group(),
    ) for clause in re.finditer(r"[^。！？!?\n]+[。！？!?]?", text))


def protected_nominalization(text, original):
    return any(original in match.group() or match.group() in original for match in _NOMINALIZED.finditer(text))


def correction(text, explanation, *, include_tense=True):
    """Return an evidence span, local replacement, and authored explanation."""
    nominal = _NOMINALIZATION.search(text)
    if nominal is not None:
        if nominal.group("predicate").startswith("でき"):
            particle = "こと"
            reasons = {
                "en": "Use the dictionary form plus ことができる to say that someone can do an activity.",
                "ja": "動作ができることを表すときは、動詞の辞書形に「ことができる」を続けます。",
                "ne": "कुनै काम गर्न सकिन्छ भन्न क्रियाको शब्दकोश रूपपछि 「ことができる」 प्रयोग गर्नुहोस्।",
            }
        else:
            particle = "の"
            reasons = {
                "en": "Add の to turn the activity into a noun-like clause before が. こと is also possible here.",
                "ja": "動作を「好き」などの対象にするには、動詞の辞書形の後に「の」を付けます。「こと」も使えます。",
                "ne": "कामलाई मन पर्ने वा मन नपर्ने कुराका रूपमा जनाउन क्रियाको शब्दकोश रूपपछि 「の」 थप्नुहोस्। यहाँ 「こと」 पनि प्रयोग गर्न सकिन्छ।",
            }
        return nominal.span(), nominal.group("verb") + particle + "が", reasons[explanation]

    adjective = _ADJECTIVE_PAST.search(text)
    if adjective is not None:
        alternative = adjective.group("stem") + "かったです"
        reasons = {
            "en": "For the polite past of an い-adjective, change the final い to かった and add です.",
            "ja": "い形容詞の丁寧な過去形は、語尾の「い」を「かった」に変えて「です」を付けます。",
            "ne": "い-विशेषणको विनम्र भूतकाल बनाउन अन्तिम 「い」 लाई 「かった」 मा बदलेर 「です」 थप्नुहोस्।",
        }
        return adjective.span(), alternative, reasons[explanation]

    stacked = _POLITE_STACK.search(text)
    if stacked is not None:
        reasons = {
            "en": "This verb ending is already polite and in the past. Omit the extra です.",
            "ja": "この動詞の語尾はすでに丁寧な過去形なので、後ろに「です」を付けません。",
            "ne": "क्रियाको यो रूप पहिल्यै विनम्र भूतकालमा छ। त्यसपछि 「です」 थप्नु पर्दैन।",
        }
        return stacked.span(), stacked.group().removesuffix("です"), reasons[explanation]

    location = _EVENT_LOCATION.search(text)
    if location is not None:
        reasons = {
            "en": "Use で for the place where an action happens. Here the place is the setting for the activity.",
            "ja": "動作が行われる場所には「で」を使います。この文では、その場所で動作をしています。",
            "ne": "कुनै काम हुने ठाउँ जनाउन 「で」 प्रयोग गर्नुहोस्। यहाँ त्यो ठाउँ काम भएको स्थान हो।",
        }
        return location.span(), location.group("place") + "で", reasons[explanation]
    return next(tense_corrections(text, explanation), None) if include_tense else None
