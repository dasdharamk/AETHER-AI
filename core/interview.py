"""Authored offline interview scenarios and a bounded, evidence-based question flow."""

import re
import unicodedata
from dataclasses import dataclass


DIFFICULTIES = {"Beginner": 2, "Intermediate": 3, "Advanced": 4}


@dataclass(frozen=True)
class Criterion:
    labels: tuple[str, str, str]
    signal: str
    question: str
    short: str = ""

    def matches(self, text, targeted=False):
        return bool(re.search(self.signal, text) or (targeted and self.short and re.fullmatch(self.short, text)))


@dataclass(frozen=True)
class Interview:
    id: str
    title: str
    opening: str
    checks: tuple[Criterion, ...]
    star: bool = False

    @property
    def skill(self):
        return f"interview.{self.id}.practice"

    def outline(self, language):
        labels = (check.labels[language] for check in self.checks)
        if self.star:
            return " → ".join(f"{step} [{label}]" for step, label in zip("STAR", labels))
        return " → ".join(f"[{label}]" for label in labels)


def check(en, ja, ne, signal, question, short=""):
    return Criterion((en, ja, ne), signal, question, short)


BACKGROUND = check("study, work, or field", "学び・仕事・分野", "अध्ययन, काम वा क्षेत्र",
                   r"学ん|学び|専攻|研究|勉強|大学|学校|職業|分野|担当|携わ|勤務|働|経験|初心者|未経験",
                   "これまで取り組んできた分野を一つ教えていただけますか。")
ACTION = check("your specific action", "自分で取った具体的な行動", "आफूले गरेको ठोस काम",
               r"(?:工夫|練習|作成|記録|整理|比較|相談|提案|確認|検証|設計|実装|改善|集計)(?:し|を(?:行|おこな|始め))|試し|作り|見直|調べ|聞き取",
               "その中で、ご自身が取った具体的な行動を一つ教えていただけますか。")
RESULT = check("an observed result", "確認できた結果", "देखिएको नतिजा",
               r"結果(?:として|は|、)|できるようにな|減り|減っ|増え|達成|成功|完了|短縮|短くな|改善され|改善につな|評価され|好評|間に合|解決|入賞|表彰|につなが",
               "その行動の結果、どのような変化がありましたか。")
CONTRIBUTION = check("how you would contribute", "入社後の貢献", "काममा दिने योगदान",
                     r"貢献|生かし|活かし|役立て|お役に立|支えたい|改善したい|提供したい",
                     "その経験や関心を、入社後どのように生かしたいですか。")
STAR = (
    check("situation", "状況", "परिस्थिति", r"授業|ゼミ|研究|部活|サークル|実習|アルバイト|ボランティア|チーム|活動|プロジェクト|大会",
          "その経験が始まった時の状況を教えていただけますか。"),
    check("task or goal", "課題・目標", "जिम्मेवारी वा लक्ष्य", r"課題|目標|役割|任され|担当|必要|問題|求めら|係を|責任",
          "その場面でのご自身の役割や目標は何でしたか。"),
    ACTION, RESULT,
)


INTERVIEWS = (
    Interview("introduction", "自己紹介", "これまでのご経験を含め、簡潔に自己紹介をお願いいたします。", (
        BACKGROUND,
        check("an interest or professional focus", "関心・仕事の軸", "रुचि वा कामको मुख्य दिशा",
              r"関心|興味|得意|強み|専門(?:分野|は|として|にした)|志望|目指|取り組ん|を中心に|力を入れ|を軸に",
              "その中で特に関心のある分野は何ですか。"),
        ACTION, CONTRIBUTION,
    )),
    Interview("strengths", "自己PR", "ご自身の強みを、具体的な経験とあわせて教えてください。", (
        check("a named strength", "ご自身の強み", "आफ्नो सबल पक्ष", r"強み|得意|自信|粘り強|協調|丁寧さ|責任感|継続力|対応力|工夫する力",
              "ご自身の強みを一つ挙げていただけますか。"),
        ACTION, RESULT, CONTRIBUTION,
    )),
    Interview("motivation", "志望動機", "当社を志望された理由をお聞かせください。", (
        check("a feature of this employer or role", "会社・職種の特徴", "कम्पनी वा भूमिकाको विशेषता",
              r"(?:御社|貴社|事業|サービス|製品|仕事|職種|職務|取り組み|理念|求人|方針|開発)[^。]{0,36}(?:魅力|関心|興味|共感|惹か|志望)|魅力を感じ|に共感",
              "当社の事業や仕事のどの点に関心を持たれましたか。"),
        check("a reason or connection to your experience", "理由・経験とのつながり", "कारण वा अनुभवसँगको सम्बन्ध",
              r"からです|ためです|ので|経験|学ん|以前|きっかけ|続けて|重視|と考え|だから",
              "その点に関心を持ったきっかけは何ですか。"),
        CONTRIBUTION, ACTION,
    )),
    Interview("strength-weakness", "長所・短所", "ご自身の長所と短所を一つずつ教えてください。", (
        check("strength", "長所", "सबल पक्ष", r"長所|強み|得意|粘り強|協調|責任感",
              "ご自身の長所を一つ挙げていただけますか。"),
        check("weakness", "短所", "सुधार गर्नुपर्ने पक्ष", r"短所|弱み|苦手|しすぎ|し過ぎ|になりがち",
              "では、改善したい点を一つ挙げていただけますか。"),
        check("a step to manage the weakness", "短所への対策", "कमजोरी सुधार्ने उपाय",
              r"対策|ようにして|意識して|心がけ|工夫|ルール|見直|タイマー|優先順位|時間を決め",
              "その短所に対して、普段どのような対策を取っていますか。"),
        RESULT,
    )),
    Interview("student", "学生時代に力を入れたこと", "学生時代に力を入れたことについて教えてください。", STAR, star=True),
    Interview("goals", "将来の目標", "今後、どのような仕事や役割を目指していますか。", (
        check("a career goal", "目指す仕事・役割", "लक्षित काम वा भूमिका",
              r"目指|目標|なりたい|担いたい|担当したい|携わりたい|実現したい|できるようになりたい",
              "目指している役割を、もう少し具体的に教えていただけますか。"),
        check("a concrete next step", "具体的な次の一歩", "अर्को ठोस कदम",
              r"勉強|練習|学び|学習|身につけ|身に付け|取り組|経験を積|研修|資格|実践|実務で",
              "その目標に近づくため、まず何に取り組みますか。"),
        check("a time frame", "時期・期限", "समयसीमा",
              r"入社後|[0-9一二三四五六七八九十]+(?:年|か月|ヶ月|ヵ月)|半年|来年|今年|将来的|最初の|まず|当面",
              "その取り組みを、いつ頃までに進めたいですか。", r"(?:半年|[0-9一二三四五六七八九十]+(?:年|か月|ヶ月))(?:以内|後|まで)?です[。.]?"),
        CONTRIBUTION,
    )),
    Interview("it-engineer", "ITエンジニア", "アプリの動作が遅いと報告を受けた場合、どう調査しますか。", (
        check("a first diagnostic step", "最初の調査手順", "सुरुको जाँच",
              r"再現|ログ|計測|測定|監視|原因|切り分け|メトリクス|負荷|確認|計る",
              "最初にどの情報を確認しますか。"),
        check("how to verify the improvement", "改善の検証方法", "सुधार जाँच्ने तरिका",
              r"テスト|比較|再計測|測り直|改善前|改善後|ベンチマーク|同じ条件|検証",
              "改善できたことを、どのように確かめますか。"),
        check("success measure", "評価の指標", "सफलता मापन",
              r"応答時間|処理時間|秒|レイテンシ|p95|負荷|エラー率|メモリ|CPU|しきい値",
              "どの数値や基準で改善を判断しますか。"),
        check("a trade-off or possible side effect", "トレードオフ・副作用", "सीमा वा सम्भावित असर",
              r"副作用|影響|引き換え|トレードオフ|ただし|一方|負担|リスク|コスト|精度|鮮度|不整合",
              "その対応で起こり得る副作用を一つ挙げていただけますか。"),
    )),
    Interview("system-engineer", "システムエンジニア", "利用部門から曖昧な要望を受けた場合、要件をどう整理しますか。", (
        check("clarify the users’ needs", "利用者の目的・課題の確認", "प्रयोगकर्ताको आवश्यकता बुझ्ने",
              r"ヒアリング|聞き取|聞きま|聞いて|質問|利用者|利用部門|要件|目的|業務の流れ|現状|課題",
              "利用部門に最初に何を確認しますか。"),
        check("agree on priorities or acceptance", "優先順位・合意・受入条件", "प्राथमिकता, सहमति वा स्वीकृति",
              r"優先|合意|受入|受け入れ|受入条件|共有|認識を|レビュー|承認|すり合わせ",
              "整理した要件を、利用部門とどのように確認しますか。"),
        check("validation method", "要件を検証する方法", "आवश्यकता जाँच्ने विधि",
              r"試作|プロトタイプ|試験|テスト|デモ|操作確認|確認会|検証",
              "要件が満たされたことを、どの方法で検証しますか。"),
        check("risk or constraint", "制約・リスク", "सीमा वा जोखिम",
              r"制約|予算|期限|リスク|依存|影響|運用|工数|セキュリティ|保守",
              "事前に確認しておきたい制約やリスクは何ですか。"),
    )),
    Interview("manners", "面接マナー", "面接室に入った場面です。面接官にどのように挨拶しますか。", (
        check("polite entrance greeting", "入室時の挨拶", "प्रवेशको अभिवादन",
              r"失礼いたします|失礼します|こんにちは|おはようございます",
              "入室時の挨拶をお願いします。"),
        check("thanks or a polite opening", "お礼・面接開始の挨拶", "धन्यवाद वा सुरुवाती अभिवादन",
              r"よろしく(?:お願い|お願)|お時間[^。]{0,24}ありがとう|ありがとうございます",
              "面接を始めるときの挨拶を一言お願いできますか。"),
        check("confirm before taking a seat", "着席前の一言", "बस्नुअघिको विनम्र वाक्य",
              r"座ってもよろし|着席してもよろし|お掛けしても|お掛けしてよろし|どうぞ.*失礼",
              "着席前に一言添えるとしたら、何とお伝えしますか。"),
    )),
    Interview("closing", "面接の締めくくり", "以上で面接を終わります。最後に一言お願いいたします。", (
        check("thanks", "面接へのお礼", "अन्तर्वार्ताका लागि धन्यवाद",
              r"ありがとうございま|感謝申し上げ|お礼申し上げ",
              "面接の機会をいただいたお礼を、どのように伝えますか。"),
        check("polite closing or exit", "結び・退室時の挨拶", "समापन वा बिदाइको अभिवादन",
              r"失礼(?:いたし|し)ます|よろしく(?:お願い|お願)",
              "退室するときは、どのように挨拶しますか。"),
        check("a relevant closing detail", "面接内容に触れた一言", "अन्तर्वार्ताको विषयबारे एउटा कुरा",
              r"説明|お話|理解|関心|勉強|業務|お聞き|教えて|志望",
              "面接で伺った内容に触れて締めくくるなら、何とお伝えしますか。"),
    )),
)
BY_SKILL = {item.skill: item for item in INTERVIEWS}
FINISH = "お答えいただき、ありがとうございました。"
REDIRECT = "恐れ入りますが、今の質問に沿ってお答えください。"
THANKS = "ありがとうございます。"
# State contains only rubric indices. The existing LearningSession holds the
# two latest turns and the dashboard keeps its existing bounded log.
@dataclass
class InterviewPractice:
    interview: Interview
    difficulty: str
    covered: frozenset[int] = frozenset()
    asked: frozenset[int] = frozenset()
    pending: int | None = None
    complete: bool = False

    @property
    def checks(self):
        count = DIFFICULTIES[self.difficulty]
        if self.interview.star and count < 4:
            return tuple(self.interview.checks[index] for index in ((2, 3) if count == 2 else (0, 2, 3)))
        return self.interview.checks[:count]

    def evaluate(self, text, mode):
        text = unicodedata.normalize("NFKC", text.strip())
        found = frozenset(index for index, criterion in enumerate(self.checks)
                          if criterion.matches(text, index == self.pending))
        if (self.interview.id in ("introduction", "strengths", "motivation")
                and not self.covered and self.pending is None and 0 not in found):
            found -= {index for index, criterion in enumerate(self.checks) if criterion in (ACTION, RESULT)}
        covered = self.covered | found
        remaining = tuple(index for index in range(len(self.checks)) if index not in covered)
        next_index = next((index for index in remaining if index not in self.asked), None)
        if next_index is None:
            reply = FINISH
        elif found:
            reply = THANKS
        else:
            reply = "大丈夫です。質問を一つずつ確認しましょう。" if mode == "Friend" else REDIRECT
        question = self.checks[next_index].question if next_index is not None else ""
        return covered, next_index, reply, question

    def record(self, covered, next_index):
        self.covered = covered
        self.pending = next_index
        self.complete = next_index is None
        if next_index is not None:
            self.asked |= {next_index}


SCORE_TEXT = {
    "en": (
        "Language accuracy: {language}/4 (start at 4, subtract 1 per verified issue in this reply).",
        "Answer structure: {covered}/{total} (1 per rubric item detected in this practice round).",
        "Detected: {present}\nTo add: {missing}",
        "Next improvement: {missing}",
        "Practice scores use offline patterns and do not predict hiring decisions.",
        "Answer outline",
    ),
    "ja": (
        "言語の正確さ：{language}/4（4点から今回の回答で確認できた誤り1件につき1点減点）。",
        "回答の構成：{covered}/{total}（この練習で確認できた項目1つにつき1点）。",
        "確認できた項目：{present}\n補う項目：{missing}",
        "次に補う項目：{missing}",
        "この点数はオフラインの練習用で、採用結果を予測するものではありません。",
        "回答の組み立て",
    ),
    "ne": (
        "भाषाको शुद्धता: {language}/4 (४ बाट सुरु गरी यो उत्तरमा पुष्टि भएको हरेक त्रुटिका लागि १ अङ्क घट्छ)।",
        "उत्तरको संरचना: {covered}/{total} (यो अभ्यासमा भेटिएको प्रत्येक मापदण्डका लागि १ अङ्क)।",
        "भेटिएका पक्ष: {present}\nथप्नुपर्ने पक्ष: {missing}",
        "अर्को सुधार: {missing}",
        "यी अङ्क अफलाइन अभ्यासका लागि हुन्। तिनले नियुक्तिको नतिजा बताउँदैनन्।",
        "उत्तरको रूपरेखा",
    ),
}


def score_summary(practice, covered, error_count, mode, language, *, review=False):
    accuracy, structure, details, next_step, notice, outline = SCORE_TEXT[language]
    index = ("en", "ja", "ne").index(language)
    present = [criterion.labels[index] for i, criterion in enumerate(practice.checks) if i in covered]
    missing = [criterion.labels[index] for i, criterion in enumerate(practice.checks) if i not in covered]
    lines = [accuracy.format(language=max(0, 4 - error_count)),
             structure.format(covered=len(covered), total=len(practice.checks))]
    if mode != "Friend" or review:
        lines.append(details.format(present=" · ".join(present) or "—", missing=" · ".join(missing) or "—"))
    elif missing:
        lines.append(next_step.format(missing=missing[0]))
    if (missing and mode != "Friend") or review:
        lines.append(f"{outline}\n{practice.interview.outline(index)}")
    lines.append(notice)
    return "\n".join(lines)
