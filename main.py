import argparse
import asyncio
import sqlite3
import sys
from contextlib import ExitStack

from automation.commands import execute_action, recognize_action
from core.commands import CHAT_STATUS, EXIT_CONFIRMATION, chat_error, reply_for
from core.conversation import Conversation, ConversationError, ConversationProvider
from core.controller import (
    MemoryPressure,
    SessionInUse,
    activity_scope,
    application_lock,
    assistant_reply,
    available_memory_gib,
    confirm,
    emit_event,
    health_event,
    live_conversation_scope,
    needs_fresh_microphone_consent,
    next_command,
    output as print,
    recognized_speech,
    refresh_microphones,
    require_memory,
    session_closing,
    transcript_review,
)
from core.diagnostics import collect_diagnostics
from core.intent import LANGUAGES, confirms_exit, typed_language
from core.ollama import OllamaProvider
from core.routing import route
from memory.commands import MEMORY_COMMANDS, handle_memory_command
from memory.store import MemoryStore
from voice.speaker import speak, speak_localized
from vision.commands import handle_camera, recognize_camera
from vision.responses import QUERIES
from vision.session import CameraSession


def speak_offline(text: str) -> None:
    try:
        speak(text)
    except Exception as error:
        health_event("error")
        print(f"Windows speech unavailable: {error}", file=sys.stderr)


def command_loop(
    local_provider: ConversationProvider | None = None,
    cloud_provider: ConversationProvider | None = None,
    *,
    memory_store: MemoryStore | None = None,
    camera_session: CameraSession | None = None,
) -> None:
    with ExitStack() as cleanup, (camera_session if camera_session is not None else CameraSession()) as camera:
        cleanup.callback(transcript_review.reset, transcript_review.set(False))
        _command_loop(camera, local_provider, cloud_provider, memory_store, cleanup)


HELP = """AETHER commands
  Voice: /talk, /mic, /mic use <id>, /mic default, /mic test, /language auto|en|ne|ja
  Speech review: /transcript repeat|confirm
  Built-in: hello, time, date, who are you, stop
  Local chat: /chat <message>, /reset
  Memory: /remember, /recall, /memories, /forget
  Windows: open my project, system status, take a screenshot
  Vision: /camera [index], /camera list, /vision objects, /hand
  Close preview: /camera stop, /vision stop, /hand stop
  Vision questions: What can you see? Can you see me? How many people can you see? What gesture am I showing?
  Status: /diagnostics | Help: /help | Exit: stop
Camera and microphone use require consent. Online voices are optional via /cloud."""


def _command_loop(
    camera: CameraSession,
    local_provider: ConversationProvider | None,
    cloud_provider: ConversationProvider | None,
    memory_store: MemoryStore | None,
    cleanup: ExitStack,
) -> None:
    print("Try 'time', /talk, /camera, or /chat <message>. Use /help for all commands or /diagnostics for status.")
    microphone_allowed = False
    microphone_id = None
    speech_language = None
    cloud_voices = {}
    local_chat = Conversation(local_provider if local_provider is not None else OllamaProvider())
    cloud_chat = Conversation(cloud_provider) if cloud_provider is not None else None
    release_whisper = None
    store = memory_store if memory_store is not None else MemoryStore()

    def release_speech_model(*, strict=False):
        if release_whisper is not None:
            try:
                release_whisper()
            except RuntimeError as error:
                if strict:
                    raise RuntimeError("Could not release Whisper. Retry the command or restart AETHER.") from error
                print(f"Could not release Whisper: {error}", file=sys.stderr)

    cleanup.callback(release_speech_model)

    def prepare_preview():
        if session_closing():
            raise EOFError
        release_speech_model(strict=True)
        if session_closing():
            raise EOFError

    while True:
        text = next_command(lambda: collect_diagnostics(camera, local_chat.provider, microphone_id, microphone_allowed)).strip()
        command = text.casefold()
        parts = text.split(maxsplit=1)
        verb = parts[0].casefold() if parts else ""
        if command == "/conversation":
            with live_conversation_scope() as stop:
                if stop is None:
                    print("Start Live Conversation from the AETHER dashboard.")
                    continue
                if stop.is_set():
                    continue
                consent = confirm(
                    "Start Live Conversation? The microphone listens between replies until you stop. "
                    "The microphone is off during replies by default. If you enable experimental "
                    "acoustic interruption in dashboard Settings, the microphone also screens input during playback. "
                    "Audio stays in memory and is processed locally. [y/N] "
                )
                if consent.strip().casefold() not in {"y", "yes"} or stop.is_set():
                    continue
                try:
                    from voice.listener import release_model
                    from voice.live import run_live

                    release_whisper = release_model

                    def can_keep_models():
                        return not camera.running() and available_memory_gib() >= 4

                    def find_memories(utterance):
                        try:
                            return [memory.text for memory in store.search(utterance, limit=3)]
                        except (OSError, sqlite3.Error):
                            print("Local memory is unavailable. Continuing without saved memories.")
                            return []

                    def reply_live(utterance, language):
                        if language == "ne" and route(utterance, language) == "greeting":
                            return reply_for("greeting", language)
                        if not can_keep_models():
                            release_speech_model(strict=True)
                        require_memory("Ollama")
                        memories = find_memories(utterance)
                        with activity_scope("thinking"):
                            return local_chat.reply(utterance, language, memories=memories, spoken=True)

                    if isinstance(local_chat.provider, OllamaProvider):
                        from voice.realtime import run_realtime

                        run_realtime(stop, local_chat, language=speech_language, device_id=microphone_id,
                                     can_keep_models=can_keep_models, memories=find_memories)
                    else:
                        run_live(stop, reply_live, language=speech_language, device_id=microphone_id)
                except ConversationError as error:
                    print(chat_error(str(error), speech_language or "en"))
                except Exception as error:
                    print(f"Live Conversation ended: {error}")
                finally:
                    release_speech_model()
            continue
        if command == "/help":
            print(HELP)
            continue
        if command == "/diagnostics":
            print(collect_diagnostics(camera, local_chat.provider, microphone_id, microphone_allowed).text())
            continue
        if verb in MEMORY_COMMANDS:
            argument = parts[1] if len(parts) == 2 else ""
            try:
                if handle_memory_command(store, verb, argument, speech_language or typed_language(argument)):
                    local_chat.reset()
            except (OSError, sqlite3.Error):
                print("Local memory is unavailable. Check the database folder and try again.")
            continue
        if command == "/reset":
            local_chat.reset()
            if cloud_chat is not None:
                cloud_chat.reset()
            emit_event("conversation_reset", None)
            print(CHAT_STATUS[speech_language or "en"][1])
            continue
        mic_option = parts[1].casefold() if verb == "/mic" and len(parts) == 2 else ""
        if verb == "/mic" and mic_option != "test":
            try:
                from voice.listener import input_device, input_devices

                if not mic_option:
                    refresh_microphones()
                    print("\n".join(input_devices(microphone_id)) or "No microphone inputs found.")
                elif mic_option == "default":
                    microphone_id = None
                    print("Using the Windows default microphone.")
                elif mic_option.startswith("use "):
                    index = mic_option[4:].strip()
                    if not index.isdecimal() or len(index) > 6:
                        raise ValueError("Use /mic use <device number> from /mic.")
                    device = input_device(int(index))
                    microphone_id = int(index)
                    print(f"Selected microphone {microphone_id}: {device['name']}.")
                else:
                    print("Use /mic, /mic use <device number>, /mic default, or /mic test.")
            except Exception as error:
                print(f"Microphone setting unavailable: {error}. Use /mic to check your devices.")
            finally:
                emit_event("microphone_selected", microphone_id)
            continue

        if verb == "/transcript":
            selection = parts[1].casefold() if len(parts) == 2 else ""
            if selection in {"repeat", "confirm"}:
                transcript_review.set(selection == "confirm")
            elif selection:
                print("Use /transcript repeat or /transcript confirm.")
                continue
            print(f"Uncertain speech: {'confirm transcript' if transcript_review.get() else 'ask to repeat'}.")
            continue

        if verb == "/language":
            if len(parts) == 1:
                print(f"Speech recognition language: {speech_language or 'auto'}.")
            elif (selection := parts[1].casefold()) in {"auto", *LANGUAGES}:
                speech_language = None if selection == "auto" else selection
                print(f"Speech recognition language: {speech_language or 'auto'}.")
            else:
                print("Use /language auto, /language en, /language ne, or /language ja.")
            emit_event("language_selected", speech_language or "auto")
            continue

        if command == "/cloud":
            if cloud_voices:
                cloud_voices = {}
                print("Online voices disabled.")
                continue
            consent = confirm("Send AETHER's reply text to Microsoft Edge speech for this session? [y/N] ")
            if consent.strip().casefold() in {"y", "yes"}:
                try:
                    from voice.cloud_speaker import available_voices

                    cloud_voices = asyncio.run(available_voices())
                    print("Online voices:", ", ".join(cloud_voices.values()) or "none available")
                    missing = LANGUAGES - cloud_voices.keys()
                    if missing:
                        print("No online voice for:", ", ".join(sorted(missing)))
                except Exception as error:
                    print(f"Online voices unavailable: {error}")
            continue

        spoken = command == "/talk"
        if spoken or mic_option == "test":
            fresh_consent = needs_fresh_microphone_consent()
            if fresh_consent or not microphone_allowed:
                scope = "this microphone capture" if fresh_consent else "/talk and /mic test for this session"
                consent = confirm(f"Allow {scope}? Clips stay in memory and are processed locally. [y/N] ")
                microphone_allowed = consent.strip().casefold() in {"y", "yes"}
                if not microphone_allowed:
                    continue
            try:
                from voice.listener import calibrate, listen, release_model

                if mic_option == "test":
                    calibrate(microphone_id)
                    continue
                require_memory("Whisper")
                release_whisper = release_model
                try:
                    if microphone_id is None:
                        text, language = listen(speech_language)
                    else:
                        text, language = listen(speech_language, device_id=microphone_id)
                finally:
                    if camera.running():
                        release_speech_model()
            except Exception as error:
                if not isinstance(error, MemoryPressure):
                    health_event("error")
                print(f"Voice input unavailable: {error}")
                print("Check Windows microphone permissions and /mic, or type the command.")
                continue
            if session_closing():
                return
            if not text:
                continue
            if language not in LANGUAGES:
                print(f"Detected {language}. Use /language en, /language ne, or /language ja to override it.")
                continue
            recognized_speech(text, language)
        elif text:
            language = typed_language(text)
        else:
            continue

        chat_target = local_chat
        if verb in {"/chat", "/chat-cloud"}:
            if len(parts) == 1:
                print("Use /chat <message> or /chat-cloud <message>.")
                continue
            text = parts[1]
            language = speech_language or typed_language(text)
            intent = "chat"
            if verb == "/chat-cloud":
                if cloud_chat is None:
                    print(chat_error("cloud_disabled", language))
                    continue
                if not confirms_exit(confirm(CHAT_STATUS[language][2]), language):
                    continue
                chat_target = cloud_chat
        else:
            camera_request = recognize_camera(text, language, spoken=spoken)
            if camera_request is not None:
                def prepare_camera():
                    prepare_preview()
                    if camera_request.action in {"objects", "hands"}:
                        require_memory("Vision")

                response = handle_camera(camera, camera_request, language, before_start=prepare_camera)
                if camera_request.action in QUERIES:
                    assistant_reply(response)
                else:
                    print(response)
                if camera_request.action in QUERIES:
                    try:
                        speak_localized(response, language)
                    except Exception as error:
                        print(f"Offline vision voice unavailable: {error}", file=sys.stderr)
                continue
            action = recognize_action(text, language)
            if action is not None:
                print(execute_action(action, language))
                continue
            intent = route(text, language)
            if intent == "chat":
                language = speech_language or language
        if intent == "exit" and spoken:
            prompt, cancelled = EXIT_CONFIRMATION[language]
            try:
                confirmed = confirms_exit(confirm(prompt), language)
            except (EOFError, KeyboardInterrupt):
                print()
                print(cancelled)
                continue
            if not confirmed:
                print(cancelled)
                continue
        if intent == "chat":
            try:
                if chat_target is local_chat:
                    release_speech_model(strict=True)
                    require_memory("Ollama")
                    try:
                        memories = [memory.text for memory in store.search(text, limit=3)]
                    except (OSError, sqlite3.Error):
                        print("Local memory is unavailable. Continuing without saved memories.")
                        memories = []
                    with activity_scope("thinking"):
                        response = local_chat.reply(text, language, memories=memories)
                else:
                    with activity_scope("thinking"):
                        response = chat_target.reply(text, language)
            except ConversationError as error:
                health_event("error")
                print(chat_error(str(error), language))
                continue
            except RuntimeError as error:
                print(error)
                continue
        else:
            response = reply_for(intent, language)
        assistant_reply(response)
        private_reply = intent == "chat" and chat_target is local_chat and local_chat.has_memory_context
        if language in cloud_voices and not private_reply:
            try:
                from voice.cloud_speaker import speak_cloud

                speak_cloud(response, cloud_voices[language])
            except Exception as error:
                print(f"Online speech unavailable: {error}")
                if language == "en":
                    speak_offline(response)
        elif language == "en":
            speak_offline(response)
        if intent == "exit":
            return


def main():
    parser = argparse.ArgumentParser(description="AETHER AI v0.2")
    parser.add_argument("--startup-only", action="store_true", help="Play the original greeting and exit.")
    args = parser.parse_args()

    try:
        with application_lock():
            print("================================")
            print("       AETHER AI SYSTEM")
            print("================================")
            print("Hello! I am AETHER.")
            print("Your personal AI assistant.")
            print("System initialized successfully!")
            speak_offline("Hello! I am AETHER, your personal AI assistant. All systems are ready.")
            if not args.startup_only:
                command_loop()
    except SessionInUse as error:
        print(error, file=sys.stderr)
    except (EOFError, KeyboardInterrupt):
        print()


if __name__ == "__main__":
    main()
