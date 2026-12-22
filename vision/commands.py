"""Explicit user commands for the local camera preview."""

import re
import unicodedata
from dataclasses import dataclass

import pywintypes

from core.intent import confirms_exit
from core.controller import MemoryPressure, confirm, health_event
from vision.responses import PHRASES, QUERIES, vision_reply
from vision.session import CameraSession, camera_names


@dataclass(frozen=True)
class CameraRequest:
    action: str
    index: int = 0


PATTERNS = {
    "en": {
        "hands": r"(?:start hand tracking|track my hand|show hand tracking)",
        "objects": r"(?:start object detection|detect objects|show objects)",
        "start": r"(?:please )?(?:(?:open|start|show|turn on) (?:the )?)?(?:camera|webcam|camera preview)",
        "list": r"(?:(?:list|show) (?:the )?(?:available )?(?:cameras|webcams)|camera list)",
        "stop": r"(?:(?:stop|close|turn off) (?:the )?(?:camera|webcam|camera preview|hand tracking)|camera stop)",
    },
    "ne": {
        "hands": r"(?:हात ट्र्याकिङ सुरु गर्नुहोस्|हात देखाउनुहोस्)",
        "objects": r"(?:वस्तुहरू देखाउनुहोस्|वस्तु पहिचान सुरु गर्नुहोस्)",
        "start": r"(?:कृपया )?(?:क्यामेरा|वेबक्याम) (?:खोल|खोल्नुहोस्|चलाउनुहोस्|सुरु गर्नुहोस्)",
        "list": r"(?:क्यामेरा|वेबक्याम)(?:को)? सूची(?: देखाउनुहोस्)?",
        "stop": r"(?:क्यामेरा|वेबक्याम|हात ट्र्याकिङ) बन्द (?:गर|गर्नुहोस्)",
    },
    "ja": {
        "hands": r"(?:ハンドトラッキング(?:を)?開始して|手を追跡して)(?:ください)?",
        "objects": r"(?:物体検出(?:を)?開始して|物体を検出して)(?:ください)?",
        "start": r"(?:カメラ|ウェブカメラ|カメラプレビュー)(?:を)?(?:開いて|起動して|オンにして)(?:ください)?",
        "list": r"(?:カメラ|ウェブカメラ)(?:の)?一覧(?:を表示して(?:ください)?)?",
        "stop": r"(?:カメラ|ウェブカメラ|カメラプレビュー|ハンドトラッキング)(?:を)?(?:閉じて|止めて|停止して|オフにして)(?:ください)?",
    },
}
MESSAGES = {
    "en": (
        "Open camera {index} for a live local preview? Nothing will be saved. [y/N] ",
        "Camera activation cancelled.", "Starting AETHER Camera. Press Q or Esc, or type /camera stop.",
        "Camera stopped.", "No camera preview is running.", "No camera devices reported by Windows.",
        "Camera preview already running.", "Camera action failed.",
    ),
    "ne": (
        "स्थानीय लाइभ पूर्वावलोकनका लागि क्यामेरा {index} खोल्ने? कुनै दृश्य सुरक्षित गरिने छैन। [हो/होइन] ",
        "क्यामेरा खोल्ने अनुरोध रद्द भयो।", "AETHER क्यामेरा सुरु हुँदैछ। रोक्न Q, Esc वा /camera stop प्रयोग गर्नुहोस्।",
        "क्यामेरा बन्द भयो।", "क्यामेरा चलिरहेको छैन।", "Windows ले कुनै क्यामेरा देखाएन।",
        "क्यामेरा पहिले नै चलिरहेको छ।", "क्यामेरा सञ्चालन असफल भयो।",
    ),
    "ja": (
        "カメラ {index} のローカルプレビューを開きますか？映像は保存されません。［はい／いいえ］ ",
        "カメラの起動をキャンセルしました。", "AETHERカメラを起動します。終了するにはQ、Esc、または /camera stop。",
        "カメラを停止しました。", "カメラは起動していません。", "Windowsでカメラが見つかりませんでした。",
        "カメラはすでに起動しています。", "カメラ操作に失敗しました。",
    ),
}


def recognize_camera(text: str, language: str, *, spoken: bool = False) -> CameraRequest | None:
    command = unicodedata.normalize("NFKC", text).casefold().strip()
    if not spoken and (command == "/hand" or command.startswith("/hand ")):
        parts = command.split()
        if parts == ["/hand"]:
            return CameraRequest("hands")
        if parts == ["/hand", "stop"]:
            return CameraRequest("stop")
        return CameraRequest("hand_help")
    if not spoken and (command == "/vision" or command.startswith("/vision ")):
        parts = command.split()
        if parts in (["/vision"], ["/vision", "objects"]):
            return CameraRequest("objects")
        if parts == ["/vision", "stop"]:
            return CameraRequest("stop")
        return CameraRequest("vision_help")
    if not spoken and (command == "/camera" or command.startswith("/camera ")):
        parts = command.split()
        if len(parts) == 1:
            return CameraRequest("start")
        if len(parts) == 2:
            if parts[1] in {"list", "stop"}:
                return CameraRequest(parts[1])
            if re.fullmatch(r"[0-9]", parts[1]):
                return CameraRequest("start", int(parts[1]))
        return CameraRequest("help")
    command = " ".join(command.rstrip(".!?。।").split())
    if language == "ja":
        command = command.replace(" ", "")
    for action, pattern in (PATTERNS[language] | PHRASES[language]).items():
        if re.fullmatch(pattern, command):
            return CameraRequest(action)
    return None


def handle_camera(session: CameraSession, request: CameraRequest, language: str, *, before_start=None) -> str:
    prompt, cancelled, starting, stopped, inactive, empty, already, error_message = MESSAGES[language]
    try:
        if request.action in QUERIES:
            return vision_reply(request.action, session.snapshot(), language)
        if request.action == "list":
            return "\n".join(camera_names()) or empty
        if request.action == "stop":
            return stopped if session.stop() else inactive
        if request.action == "vision_help":
            return "Use /vision, /vision objects, or /vision stop."
        if request.action == "hand_help":
            return "Use /hand or /hand stop."
        if request.action not in {"start", "objects", "hands"}:
            return "Use /camera [0–9], /camera list, or /camera stop."
        if session.running():
            return already
        try:
            approval = confirm(prompt.format(index=request.index))
        except (EOFError, KeyboardInterrupt):
            return cancelled
        if not confirms_exit(approval, language):
            return cancelled
        if before_start is not None:
            before_start()
        if request.action == "objects":
            session.start(request.index, objects=True)
        elif request.action == "hands":
            session.start(request.index, hands=True)
        else:
            session.start(request.index)
        if session.embedded is True:
            return {
                "en": "Starting the dashboard preview. Use Stop preview or /camera stop to close it.",
                "ne": "ड्यासबोर्डमा क्यामेरा सुरु हुँदैछ। बन्द गर्न Stop preview वा /camera stop प्रयोग गर्नुहोस्।",
                "ja": "ダッシュボードでカメラを起動します。終了するには Stop preview または /camera stop。",
            }[language]
        return starting
    except (OSError, RuntimeError, ValueError, pywintypes.com_error) as error:
        if not isinstance(error, MemoryPressure):
            health_event("error")
        return f"{error_message} {error}"
