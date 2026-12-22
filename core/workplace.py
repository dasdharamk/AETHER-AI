"""Authored workplace dialogue and evidence checks for the specialty catalog."""

import re
import unicodedata
from dataclasses import dataclass

from core.keigo import CLARIFY_ACTOR

CLARIFY = "恐れ入ります。もう少し確認させてください。"


@dataclass(frozen=True)
class Scenario:
    checks: tuple[tuple[str, str], ...]
    reply: str
    follow_up: str
    closing: str = "承知しました。ありがとうございます。"

    def assess(self, text):
        details = {}
        for evidence, question in self.checks:
            match = re.search(evidence, text)
            if not match:
                return False, CLARIFY, question
            details.update(match.groupdict())
        return True, self.reply.format_map(details), self.follow_up

    def continue_dialogue(self, history):
        if history and history[-1][1].endswith(self.follow_up):
            return True, self.closing, ""
        return None


CLOCK = r"(?:[0-9一二三四五六七八九十]+時(?:半|[0-9一二三四五六七八九十]+分)?|[0-9]{1,2}:[0-5][0-9])"
TIME = rf"(?:(?:午前|午後)?\s*{CLOCK}|午前中|正午|お昼|夕方)"
DATE = r"(?:明日|あした|明後日|今日|来週|[月火水木金土日]曜(?:日)?|[0-9]+日)"

SCENARIOS = {
    "business.greetings.introduce": Scenario((
        (r"初めまして|はじめまして", "初対面の挨拶からお願いできますか。"),
        (r"と申します|ともうします|担当の[^。]{1,18}です", "お名前かご担当をお聞かせいただけますか。"),
    ), "こちらこそ、よろしくお願いいたします。", "本日はどのようなご用件でしょうか。"),
    "business.greetings.request": Scenario((
        (r"資料|書類|見積書", "何をご確認すればよいでしょうか。"),
        (r"ご確認(?:いただけ(?:ます|ない)|をお願い|ください)|確認していただけ(?:ます|ない)", "どのように確認を依頼しますか。"),
    ), "承知しました。確認いたします。", "いつまでにお返事すればよろしいでしょうか。"),
    "business.telephone.take-message": Scenario((
        (r"席を外して(?:おります|います)|不在(?:にしており|です|でございます)|外出しております", "森が不在であることをお伝えいただけますか。"),
        (r"伝言(?:を)?(?:承|うけたまわ|お預かり|お聞き|伺|お伺い)", "伝言をお預かりするには、何とお伝えしますか。"),
    ), "青木です。見積書の件で、折り返しをお願いしたいです。",
        "見積書の件と、折り返しのご依頼を復唱していただけますか。"),
    "business.attendance.absence": Scenario((
        (r"体調不良|微熱|熱が|発熱|風邪|体調が[^。]{0,12}(?:悪|優れ|すぐれ)|具合が悪", "差し支えない範囲で、理由を教えていただけますか。"),
        (r"休(?:ませていただ|みをいただ|みます|みたい)|欠勤(?:いたします|します|させていただ)", "本日はお休みということでよろしいですか。"),
    ), "承知しました。どうぞお大事に。", "今日中に引き継ぎが必要な業務はありますか。"),
    "business.attendance.lateness": Scenario((
        (r"遅れ(?:ます|そう|る見込み)|遅刻(?:します|いたします|しそう)", "遅れることをどのように伝えますか。"),
        (rf"(?P<arrival>{TIME}|[0-9]+分後)[^。]{{0,18}}(?:着|到着|出社)", "何時ごろ到着する見込みですか。"),
    ), "到着の目安は{arrival}ですね。お気をつけて。", "朝の打ち合わせには間に合いそうですか。"),
    "business.attendance.reschedule": Scenario((
        (r"変更|延期|ずらし|振り替え", "打ち合わせの変更をどのようにお願いしますか。"),
        (rf"(?P<proposed>{DATE}[の、, ]*{TIME})[^。！？!?]{{0,18}}(?:いかが|どうで|お願い|いただけ|可能|よろし)",
         "代わりの候補日と時間を教えていただけますか。"),
    ), "{proposed}ですね。予定を確認いたします。", "お返事はいつまでに差し上げればよろしいですか。"),
    "keigo.register.customer": Scenario((
        (r"ご覧(?:になります|になりませんか|ください|いただけます)|見ていらっしゃいます", "お客様の「見る」という動作を、尊敬語でどう表しますか。"),
    ), "はい、資料を拝見します。", "資料はどちらにありますか。"),
    "keigo.register.self": Scenario((
        (r"(?:伺|うかが)(?:います|いたい|う予定|ってもよろしい)", "ご自身が先方に行くことを、謙譲語でどう伝えますか。"),
        (rf"(?P<arrival>{TIME})", "何時ごろお越しになりますか。"),
    ), "{arrival}ですね。お待ちしております。", "受付でどなたをお呼びすればよろしいでしょうか。"),
    "keigo.register.polite": Scenario((
        (r"終わりました|済みました|完了(?:し|いたし)ました", "作業が終わったことを、丁寧な形で伝えてください。"),
    ), "作業が完了したのですね。ありがとうございます。", "確認が必要な箇所はありますか。"),
    "keigo.relationships.internal": Scenario((
        (r"(?:森(?:部長|さん)|部長)[^。]{0,6}(?:が|は)", "誰が来る予定か伝えていただけますか。"),
        (r"いらっしゃ(?:い|る)|お越しにな", "社内で部長の動作を言うとき、どのように敬意を表しますか。"),
    ), "森部長がお越しになるんですね。", "会議室の準備は何時までに済ませましょうか。"),
    "keigo.relationships.external": Scenario((
        (r"(?:^|[。、\s]|弊社の|当社の)森(?:が|は)", "お客様に、こちらの森について肩書きを付けずにお伝えいただけますか。"),
        (r"参ります|伺います", "お客様に対して、森が行くことをどうお伝えしますか。"),
    ), "お越しいただけるとのこと、承知しました。", "森様は何時ごろ到着されますか。"),
}

PHONE = "business.telephone.take-message"
PHONE_REPEAT = SCENARIOS[PHONE].follow_up


def assess_workplace(skill, text, history, correction=None, *, clarify_actor=False):
    scenario = SCENARIOS.get(skill)
    if scenario is None:
        return None
    if correction:
        return False, "恐れ入ります。言い方をもう一度確認しましょう。", "相手との関係に合わせて、どう言い直しますか。"
    if clarify_actor:
        return False, "恐れ入ります。動作をする方を確認させてください。", CLARIFY_ACTOR
    text = unicodedata.normalize("NFKC", text)
    previous = history[-1][1] if history else ""
    if skill == PHONE and (PHONE_REPEAT in previous or "見積書の件ですね。" in previous):
        if (re.search(r"見積[書り]?[^。]{0,9}(?:件|こと)", text)
                and re.search(r"折り返[しす]|掛け直", text)
                and not re.search(r"不要|折り返し[^。]{0,9}(?:いりません|必要ありません)|掛け直[さし][^。]{0,5}(?:ません|ない)", text)):
            return True, "はい、そのとおりです。ありがとうございます。", ""
        return False, "見積書の件ですね。", PHONE_REPEAT
    continuation = scenario.continue_dialogue(history)
    if continuation:
        return continuation
    complete, reply, question = scenario.assess(text)
    if not complete and previous.startswith(CLARIFY):
        earlier = unicodedata.normalize("NFKC", history[-1][0]).rstrip("。！？!?")
        complete, reply, question = scenario.assess(f"{earlier}。{text}")
    return complete and skill != PHONE, reply, question


