"""Localized replies derived only from fresh on-device detector output."""

from vision.state import VisionSnapshot

QUERIES = frozenset({"scene", "face", "people", "gesture"})
PHRASES = {
    "en": {
        "scene": r"what (?:can|do) you see(?: right now)?",
        "face": r"can you see me(?: right now)?|do you see (?:me|a face)",
        "people": r"how many (?:people|persons) (?:can|do) you see(?: right now)?",
        "gesture": r"what (?:hand )?gesture am i (?:showing|making)|what is my gesture",
    },
    "ne": {
        "scene": r"(?:तपाईं|तिमी) के देख्नुहुन्छ|(?:अहिले )?के देख्नुहुन्छ",
        "face": r"(?:के )?(?:तपाईं )?मलाई देख्न सक्नुहुन्छ|मलाई देख्नुहुन्छ",
        "people": r"(?:तपाईं )?कति जना(?: मानिस)? देख्नुहुन्छ|कति मानिस देख्नुहुन्छ",
        "gesture": r"मैले कुन (?:हातको )?(?:इशारा|इसारा|सङ्केत) देखाइरहेको छु|मेरो हातको इशारा के हो",
    },
    "ja": {
        "scene": r"(?:今)?何が見えますか|何が見える",
        "face": r"(?:私|顔)(?:が|は)?見えますか|私が見える",
        "people": r"(?:今)?(?:人は)?何人(?:が)?見えますか|何人見える",
        "gesture": r"(?:私の|今の)?(?:手の)?ジェスチャーは何ですか|どんなジェスチャーをしていますか",
    },
}

OBJECT_TEXT = {
    "Person": ("person", "मानिस", "人"),
    "Bottle": ("bottle", "बोतल", "ボトル"),
    "Chair": ("chair", "कुर्सी", "椅子"),
    "Laptop": ("laptop", "ल्यापटप", "ノートパソコン"),
    "Mobile phone": ("mobile phone", "मोबाइल फोन", "携帯電話"),
    "Book": ("book", "किताब", "本"),
}
GESTURE_TEXT = {
    "Open palm": ("open palm", "खुला हत्केला", "開いた手のひら"),
    "Closed fist": ("closed fist", "बन्द मुट्ठी", "握りこぶし"),
    "Pinch": ("pinch", "औँलाले चिमोट्ने इशारा", "ピンチ"),
    "Pointing index finger": ("pointing index finger", "चोर औँलाले देखाउने इशारा", "人差し指で指す動作"),
    "Thumbs up": ("thumbs up", "बुढी औँला माथि", "親指を立てる動作"),
    "Hand detected": ("unclassified hand pose", "वर्गीकरण नभएको हातको मुद्रा", "分類できない手の形"),
}
TEXT = {
    "en": {
        "off": "The camera is off.",
        "waiting": "I don’t have a recent detection yet. Try again in a moment.",
        "need_objects": "Start object detection to count people.",
        "need_hands": "Start hand tracking to check a gesture.",
        "no_objects": "None of the supported objects were detected.",
        "objects": "Detected: {items}.",
        "face": "I detected a face. I can’t tell whose face it is.",
        "no_face": "I didn’t detect a face.",
        "people": "I detected {count} people.",
        "one_person": "I detected one person.",
        "gesture": "Detected gesture: {label}.",
        "no_hand": "I didn’t detect a hand.",
    },
    "ne": {
        "off": "क्यामेरा बन्द छ।",
        "waiting": "हालैको पहिचान उपलब्ध छैन। एकछिनपछि फेरि सोध्नुहोस्।",
        "need_objects": "मानिस गन्न वस्तु पहिचान सुरु गर्नुहोस्।",
        "need_hands": "इशारा पत्ता लगाउन हात ट्र्याकिङ सुरु गर्नुहोस्।",
        "no_objects": "समर्थित वस्तुहरू देखिएनन्।",
        "objects": "देखिएका वस्तुहरू: {items}।",
        "face": "एउटा अनुहार देखियो। त्यो कसको हो भन्न सक्दिनँ।",
        "no_face": "अनुहार देखिएन।",
        "people": "{count} जना मानिस देखिए।",
        "one_person": "एक जना मानिस देखियो।",
        "gesture": "देखिएको इशारा: {label}।",
        "no_hand": "हात देखिएन।",
    },
    "ja": {
        "off": "カメラは停止しています。",
        "waiting": "新しい検出結果がありません。少し待ってからもう一度聞いてください。",
        "need_objects": "人数を数えるには物体検出を開始してください。",
        "need_hands": "ジェスチャーを確認するにはハンドトラッキングを開始してください。",
        "no_objects": "対応する物体は検出されませんでした。",
        "objects": "検出した物体は{items}です。",
        "face": "顔を検出しました。誰の顔かは判別できません。",
        "no_face": "顔は検出されませんでした。",
        "people": "{count}人を検出しました。",
        "one_person": "1人を検出しました。",
        "gesture": "検出したジェスチャーは{label}です。",
        "no_hand": "手は検出されませんでした。",
    },
}


def vision_reply(action: str, snapshot: VisionSnapshot | None, language: str) -> str:
    text = TEXT[language]
    locale = ("en", "ne", "ja").index(language)
    if snapshot is None:
        return text["off"]
    if action == "people":
        if snapshot.mode != "objects":
            return text["need_objects"]
        if snapshot.objects is None:
            return text["waiting"]
        count = sum(item.name == "Person" for item in snapshot.objects.value)
        return text["one_person"] if count == 1 else text["people"].format(count=count)
    if action == "gesture" and snapshot.mode != "hands":
        return text["need_hands"]
    if action == "gesture" or (action == "scene" and snapshot.mode == "hands"):
        if snapshot.gesture is None:
            return text["waiting"]
        gesture = snapshot.gesture.value
        return text["gesture"].format(label=GESTURE_TEXT[gesture][locale]) if gesture else text["no_hand"]
    if action == "scene" and snapshot.mode == "objects":
        if snapshot.objects is None:
            return text["waiting"]
        if not snapshot.objects.value:
            return text["no_objects"]
        separator = "、" if language == "ja" else ", "
        best_scores = {}
        for item in snapshot.objects.value:
            best_scores[item.name] = max(best_scores.get(item.name, 0), item.confidence)
        items = separator.join(f"{OBJECT_TEXT[name][locale]} ({score:.0%})" for name, score in best_scores.items())
        return text["objects"].format(items=items)
    if snapshot.faces is None:
        return text["waiting"]
    return text["face"] if snapshot.faces.value else text["no_face"]
