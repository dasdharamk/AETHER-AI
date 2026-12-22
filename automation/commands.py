"""Match full user requests and dispatch only approved local actions."""

import re
import unicodedata
from enum import StrEnum

import pywintypes
import win32ui

from automation import windows
from core.intent import confirms_exit
from core.controller import confirm


class Action(StrEnum):
    CHROME = "chrome"
    CODE = "code"
    CALCULATOR = "calculator"
    NOTEPAD = "notepad"
    EXPLORER = "explorer"
    PROJECT = "project"
    STATUS = "status"
    SCREENSHOT = "screenshot"


APP_NAMES = {
    Action.CHROME: ("Chrome", "Chrome", "Chrome"),
    Action.CODE: ("VS Code", "VS Code", "VS Code"),
    Action.CALCULATOR: ("Calculator", "क्याल्कुलेटर", "電卓"),
    Action.NOTEPAD: ("Notepad", "नोटप्याड", "メモ帳"),
    Action.EXPLORER: ("File Explorer", "फाइल एक्सप्लोरर", "エクスプローラー"),
    Action.PROJECT: ("the AETHER project folder", "एथर परियोजनाको फोल्डर", "AETHERのプロジェクトフォルダー"),
}
APP_PATTERNS = {
    "en": (
        r"(?:google )?chrome(?: browser)?", r"vs code|vscode|visual studio code", r"calculator|calc", r"notepad",
        r"(?:file |windows )?explorer", r"(?:(?:my |(?:(?:the|my) )?aether (?:ai )?)?project(?: folder)?|aether folder)",
    ),
    "ne": (
        r"(?:गुगल )?क्रोम|chrome", r"भिएस कोड|भीएस कोड|vs code|vscode", r"क्याल्कुलेटर|क्यालकुलेटर|calculator",
        r"नोटप्याड|नोटपैड|notepad", r"फाइल एक्सप्लोरर|एक्सप्लोरर|file explorer",
        r"(?:मेरो |(?:एथर|एदर|aether) (?:एआई )?)?(?:परियोजना|प्रोजेक्ट)(?:(?:को)? फोल्डर)?",
    ),
    "ja": (
        r"(?:google)?chrome|(?:グーグル)?クローム", r"vscode|visualstudiocode|ヴィジュアルスタジオコード",
        r"電卓|計算機", r"メモ帳|ノートパッド", r"(?:ファイル)?エクスプローラー?",
        r"(?:(?:aether|エーテル|私)(?:の)?)?プロジェクト(?:(?:の)?フォルダ(?:ー)?)?",
    ),
}
OPEN_PATTERNS = {
    "en": r"(?:(?:could|can|would) you )?(?:please )?(?:open(?: up)?|launch|start|bring up) (?:the )?(?:{app})(?:,? please)?",
    "ne": r"(?:कृपया[ ,]+)?(?:{app})(?:लाई)? (?:खोल|खोल्नुहोस्|खोलिदिनुहोस्|खोल्नुस्)",
    "ja": r"(?:{app})(?:を)?(?:開いて|起動して|開く)(?:ください|くれる)?",
}
STATUS_PATTERNS = {
    "en": r"(?:show (?:me )?(?:the )?|check (?:the )?)?(?:system (?:status|usage)|(?:cpu|ram|memory|battery|disk)(?: (?:usage|status|level))?)",
    "ne": r"(?:सिस्टम|प्रणाली)को? स्थिति|(?:सिस्टम|प्रणाली) स्थिति|(?:ब्याट्री|डिस्क|र्‍याम|र्याम|सीपीयू)(?:को)? (?:स्थिति|प्रयोग|स्तर)(?: देखाउनुहोस्| बताउनुहोस्)?",
    "ja": r"(?:システム|パソコン)(?:の)?(?:状態|使用状況)|(?:cpu|ram|メモリ|バッテリー|ディスク)(?:の)?(?:使用率|使用状況|状態|残量)(?:を教えて(?:ください)?)?",
}
SCREEN_PATTERNS = {
    "en": r"(?:(?:could|can|would) you )?(?:please )?(?:(?:take|capture|save) (?:a )?)?screenshot(?:,? please)?",
    "ne": r"(?:कृपया[ ,]+)?स्क्रिनसट(?: लिनुहोस्| लेऊ| लिनुस्| खिच्नुहोस्)?",
    "ja": r"(?:スクリーンショット|画面キャプチャ)(?:を)?(?:撮って(?:ください)?|撮る|保存して(?:ください)?)?",
}
TEXT = {
    "en": (
        "Opening {app}.", "Could not complete the Windows action.",
        "Capture the primary display and save it locally? [y/N] ", "Screenshot cancelled.",
        "Screenshot saved to {path}", "CPU", "RAM", "Battery", "Disk", "unavailable",
    ),
    "ne": (
        "{app} खोल्दै।", "Windows आदेश पूरा गर्न सकिएन।",
        "मुख्य स्क्रिन खिचेर यो कम्प्युटरमै राख्ने? [हो/होइन] ", "स्क्रिनसट रद्द भयो।",
        "स्क्रिनसट यहाँ राखियो: {path}", "सीपीयू", "र्‍याम", "ब्याट्री", "डिस्क", "उपलब्ध छैन",
    ),
    "ja": (
        "{app}を開きます。", "Windows操作を実行できませんでした。",
        "メイン画面を撮影し、このPCに保存しますか？［はい／いいえ］ ", "撮影をキャンセルしました。",
        "スクリーンショットの保存先: {path}", "CPU", "メモリ", "バッテリー", "ディスク", "情報なし",
    ),
}


def recognize_action(text: str, language: str) -> Action | None:
    command = unicodedata.normalize("NFKC", text).casefold().strip()
    command = " ".join(command.rstrip(".!?。।").split())
    if language == "ja":
        command = command.replace(" ", "")
    if re.fullmatch(SCREEN_PATTERNS[language], command):
        return Action.SCREENSHOT
    if re.fullmatch(STATUS_PATTERNS[language], command):
        return Action.STATUS
    for action, app in zip(APP_NAMES, APP_PATTERNS[language], strict=True):
        if re.fullmatch(OPEN_PATTERNS[language].format(app=app), command):
            return action
    return None


def _status(labels: tuple[str, ...]) -> str:
    cpu_label, ram_label, battery_label, disk_label, unavailable = labels
    cpu, memory, battery, disks = windows.system_usage()
    gib = 1024**3
    total = memory["TotalPhys"]
    used = total - memory["AvailPhys"]
    battery_percent = battery["BatteryLifePercent"]
    lines = [
        f"{cpu_label}: {cpu:.1f}%",
        f"{ram_label}: {memory['MemoryLoad']}% ({used / gib:.1f}/{total / gib:.1f} GiB)",
        f"{battery_label}: {f'{battery_percent}%' if 0 <= battery_percent <= 100 else unavailable}",
    ]
    for drive, usage in disks.items():
        value = unavailable
        if usage and usage.total:
            value = f"{100 * usage.used / usage.total:.1f}% ({usage.free / gib:.1f}/{usage.total / gib:.1f} GiB free)"
        drive_name = drive.rstrip("\\").removesuffix(":")
        lines.append(f"{disk_label} {drive_name}: {value}")
    return "\n".join(lines)


def execute_action(action: Action, language: str) -> str:
    if not isinstance(action, Action):
        raise ValueError("Unapproved Windows action.")
    opened, failed, consent, cancelled, saved, *labels = TEXT[language]
    try:
        if action == Action.SCREENSHOT:
            try:
                approved = confirms_exit(confirm(consent), language)
            except (EOFError, KeyboardInterrupt):
                approved = False
            return saved.format(path=windows.capture_primary_screen()) if approved else cancelled
        if action == Action.STATUS:
            return _status(labels)
        windows.launch(action.value)
        return opened.format(app=APP_NAMES[action][("en", "ne", "ja").index(language)])
    except (OSError, pywintypes.error, win32ui.error) as error:
        return f"{failed} {error}"
