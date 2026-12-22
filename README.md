# AETHER AI v0.2

## Phase 6A Windows dashboard

```powershell
Set-Location E:\AETHER-AI
.\.venv\Scripts\python.exe gui.py
```

`main.py` still starts the terminal interface. Tkinter uses the Tcl/Tk
runtime shipped with Windows Python. This workspace was verified with
Python 3.13.17 and Tk 8.6.15, with no new Python packages.

The dashboard shows CPU and RAM, local model status, an AI core placeholder,
chat, capture controls, fresh vision detections, and a session activity log.
Resize the window or use **F11** for fullscreen and **Esc** to leave it.
The dashboard embeds the camera preview. The CLI opens its own AETHER
camera window. Click **Start mic** or
use `/talk`, approve one capture, and click **Stop mic** after speaking or
wait up to ten seconds. Camera starts also require approval every time.
Online voices are off at startup. eSpeak NG stays disabled.

The CLI and dashboard use the same command and permission handlers. One
worker serializes dashboard commands, and Tk receives results through a
queue. A lightweight telemetry worker keeps CPU, RAM, and vision snapshots
current during inference. A Windows session lock prevents a second CLI or
dashboard from competing for capture devices. Exit cancels pending consent
and capture, stops the camera, and lets an in-flight local request finish
or reach its timeout. The dashboard may remain open while that happens.

The dashboard checks available RAM before heavy work. It defers Ollama
below 2.5 GiB free and new Whisper turns below 1.25 GiB. These are budgeting
thresholds for this laptop. Lightweight commands remain available. Whisper
is released before Qwen loads, and Qwen unloads after each reply.

The idle dashboard used about 54 MiB of working set and 1.2% of one logical
CPU core during a short sample with capture and inference off.
[Dashboard screenshot](docs/aether-dashboard.png)

### Phase 6B animated HUD

The AI core uses Tk Canvas and one animation timer. Rotating rings, a
radar sweep, a pulsing core, instrument markings, and particles respond
to actual capture, inference, playback, vision, error, and memory events.
The core remains in standby when none of those operations is active.

Use the **Motion** selector to choose **Off**, **Low** (12 FPS),
**Medium** (20 FPS, default), or **High** (30 FPS). While Whisper or
Ollama runs, animation is limited to 10 FPS and particles are hidden.
Minimizing pauses the timer. The renderer uses no 3D framework or GPU
dependency. Motion quality is session-only.

**System CPU** shows total machine CPU usage. **Dashboard CPU** shows
usage of this Python process as a percentage of one logical core and
does not include separate Ollama or camera worker processes. Short system
samples can spike. View both readings before attributing high load to
the dashboard.

The command dock is anchored across the bottom. Narrow layouts move
vision and activity below the core and chat. Short or high-DPI layouts
hide secondary readings and the idle microphone detail to keep capture
controls in reach. Local model details remain available under **Diagnostics**. **F11** and
**Esc** still enter and exit fullscreen. [Wide screenshot](docs/aether-dashboard.png)
· [Compact screenshot](docs/aether-dashboard-compact.png)

Short idle samples on the Ryzen laptop, with no capture or inference active:

| Motion | Dashboard CPU, one logical core | Working set |
| --- | ---: | ---: |
| Off | 2.4% | 55.3 MiB |
| Low | 11.7% | 55.4 MiB |
| Medium | 12.2% | 55.5 MiB |
| High | 22.4% | 55.7 MiB |

System load varied during the run. These figures measure the dashboard
process only and can vary by display resolution and DPI.

### Phase 6C voice monitor and chat

Use **Input** to pick the Windows default or a listed microphone. Type
`/mic` to refresh the list after connecting a device. **Language** selects
automatic detection, English, Nepali, or Japanese. Click **Start mic**,
approve that capture, speak, and click **Stop mic** to transcribe the
captured audio. The ten-second capture limit remains in place.

The waveform displays min/max values from the most recent 200 ms microphone
block. It shows measured input dBFS, relative strength, a quiet/silence
indicator, and recording time. The waveform uses a compressed visual
amplitude scale so quiet audio is visible. Its dBFS reading is unscaled.
The silence indicator is based on level; Whisper still uses a separate
speech detector before transcription. The waveform clears when capture
ends.

The HUD listens during capture, processes while Whisper transcribes,
thinks while a chat provider replies, and speaks when offline TTS reports
utterance playback. It never invents a waveform for speech output.
Recognized text is shown only after Whisper returns it. Nepali remains
text-only when an offline voice is unavailable, and eSpeak stays disabled.

Conversation entries distinguish typed input, recognized speech, and
AETHER replies. They show local timestamps and scroll to the latest entry.
**Copy reply** copies the latest AETHER response. **Clear** clears the
visible conversation and session context while retaining approved SQLite
memories. Audio and ordinary chat are kept in memory and are not saved.

| Shortcut | Action |
| --- | --- |
| **Enter** in the command field | Send |
| **Ctrl+M** | Request mic capture or stop the current capture |
| **Ctrl+Shift+C** | Copy the latest reply |
| **Ctrl+L** | Clear conversation |
| **F11** / **Esc** | Enter / leave fullscreen |

With Motion at Medium, a short native test measured 11.6% of one logical
CPU core and a 55.7 MiB working set at idle. Rendering synthetic PCM
envelopes at capture cadence with the voice libraries loaded measured
16.5% of one core and 80.2 MiB. Neither sample included a loaded Whisper
model or a physical capture device.

AETHER starts with its offline Windows greeting, then accepts typed or spoken
commands in Nepali, English, and Japanese. It recognizes greetings, local
time and date requests, questions about its identity, and exit requests.
Intent recognition runs locally and needs no API keys.

### Phase 6D embedded vision

In `gui.py`, choose **Camera** for face presence, **Objects**
for supported object labels and confidence, or **Track hand** for the
21-point skeleton and recognized gesture. Each start asks for explicit
approval. To change detection modes, use **Stop preview**, then choose
the next mode and approve the new session. The same camera requests work
through the existing multilingual typed and spoken commands.

Use **AI Core**, **Camera**, or **Split** to change the display, and
**Expand** to give the preview more room. Chat, microphone controls, and
the live vision summary stay available. The preview displays measured FPS
and inference latency. Stopping the camera restores **AI Core**.
Minimizing the dashboard stops capture. Restore the window and approve a
new session to resume.

OpenCV captures and annotates frames in a separate local worker. An
anonymous Windows memory mapping holds only the newest RGB frame, with
a maximum size of about 0.88 MiB. Tk skips incomplete, duplicate, and
stale frames. The embedded preview is capped at 12 FPS, or 6 FPS during
speech transcription or local AI inference. **AI Core** view skips preview
frame transfers while the approved camera session can still update
detections. AETHER saves no camera images or video.

[Expanded camera screenshot](docs/aether-embedded-camera.png) ·
[Split view screenshot](docs/aether-embedded-split.png)

Both screenshots use an in-memory synthetic frame. For a live check, start
the dashboard with the command above, approve a mode, switch views, and
try a typed command or a consented microphone turn before stopping the
camera. Confirm that the camera indicator switches off.

A short synthetic test with Medium motion and OpenCV loaded measured
13.0% of one logical CPU core and 63.4 MiB at idle. With the embedded
face preview it measured 13.5%, 72.0 MiB, and 11.2 FPS. Split view with the
inference pressure flag measured 18.7%, 73.2 MiB, and 5.8 FPS.
This test ran the preview worker in a thread within the benchmark process.
It excluded physical capture, Whisper, Ollama, and the object and hand models.

### Phase 6E dashboard stability

Open **Settings** to change motion quality, microphone, speech language,
or vision preview quality. Low, Medium, and High cap the rendered preview
at 320 × 240, 480 × 360, and 640 × 480 respectively. The setting changes
frame transfer and display size. Detection continues at its existing
resolution. Settings apply for the current session. The dashboard keeps
the command dock and capture controls available in compact and fullscreen
layouts.

When **AI Core** is selected, the camera worker skips overlays and RGB
conversion and runs its detection loop at up to 6 FPS. A visible preview
uses up to 12 FPS, reduced to 6 FPS during local inference. The microphone
waveform reuses its canvas items and skips repeated envelopes. A minimize
request stops the camera even when its lifecycle lock is temporarily busy.

The command worker serializes local inference. The dashboard checks free
RAM before Whisper (1.25 GiB), Ollama (2.5 GiB), and object or hand model
startup (0.75 GiB). Camera inference can run at reduced cadence alongside
Whisper or Ollama when the memory check passes. If Whisper fails to unload,
AETHER defers the next model transition and allows a retry. Use
**Diagnostics** to check model availability after a camera worker exits.

Phase 7 can read a timestamped gesture event from the active hand session
after a recognized pose has held for at least 120 ms. Held poses do not
repeat and events expire after two seconds. Ending the session clears the
event. Gestures never trigger actions in Phase 6E.

With the workspace's local Ollama server running, repeat the synthetic
benchmark from the project folder:

```powershell
.\.venv\Scripts\python.exe -m scripts.benchmark_phase6e
```

The benchmark feeds blank frames through OpenCV, renders a real Tk
dashboard, and uses memory-only synthetic audio. It exercises the installed
Whisper and Qwen models. The preview runs in a benchmark thread, while Ollama
runs separately. Timing and working-set samples reflect this setup. Physical
camera and microphone drivers are outside the automated checks.

One run on the Windows workspace with Medium motion and High preview quality:

| Workload | Elapsed | Rendered FPS | Longest Tk callback interval | Peak benchmark working set | Minimum system free RAM |
| --- | ---: | ---: | ---: | ---: | ---: |
| Camera + waveform + HUD | 4.02 s | 10.9 | 47 ms | 95.7 MiB | 3.83 GiB |
| Camera + Whisper | 4.33 s | 5.5 | 221 ms | 792.9 MiB | 3.15 GiB |
| Camera + Ollama | 5.14 s | 5.8 | 40 ms | 181.8 MiB | 1.86 GiB |

The Ollama working-set figure covers the benchmark process. Its minimum
free-RAM figure reflects the whole system. Cold Whisper produced a short
UI callback delay in this run.

### Phase 7A touchless virtual cursor

After updating the code, stop the preview and exit the dashboard before
relaunching AETHER. In VS Code, stop the debug session and launch it again.
The dashboard and its Python camera subprocess keep their imported code
until they exit. Start **Track hand** and approve camera and Gesture Lab
access again after relaunching.

In Gesture Lab, **Live debug** asks for separate permission to show the
camera and its hand skeleton beside the cursor. The preview identifies the
worker's Python and OpenCV versions and PID, shows video frames received
and palm scans attempted, and reports palm and pose scores against their
cutoffs. A dash for the palm score means no full-frame scan ran on that
tracking update. Landmark 8 coordinates appear after Gesture Control is
approved. The live rejection reason stays visible during acquisition
and tracking pauses. The debug preview keeps running, and the cursor resumes
automatically when the hand is tracked again.
**Close debug** hides the preview without
changing separately approved cursor tracking. Leaving the lab or stopping
the camera ends the debug session. Debug frames are displayed locally in
memory and are never saved or sent.

Palm acquisition uses a 50% score cutoff. The pose model must still reach
75% and return valid landmarks before the cursor receives coordinates.
After a missed acquisition, the worker alternates between a full-frame
search and a search of the central 75% of the frame. Each search uses one
palm inference. Keep the whole hand in view while changing finger poses.

1. Open the dashboard. Choose **Track hand** and approve the hand camera.
   Use the camera preview to check your framing and lighting. Keep the
   entire hand and the area you can comfortably reach inside the frame.
2. In the view selector, choose **Gesture Lab**. Click **Gesture Control OFF**
   and approve the separate cursor prompt. **WAITING FOR HAND** stays on
   until your hand is acquired. Extend your index finger, fold the other fingers, and move the
   cyan cursor between the circles. Try opening and closing the other fingers
   while keeping the index tip in view. The cursor should keep following the
   tip as the pose label changes. **Mirror** starts enabled. Toggle it if horizontal motion
   feels reversed. Start with **Normal** sensitivity.
3. Click **Calibrate**. Point to the upper-left corner of your comfortable
   range, hold briefly, then click **Set upper left** with your other hand.
   Repeat at the lower-right corner and click **Set lower right**. Keep
   both points inside the camera frame and move at least 15% of the frame
   along each axis. Corner capture uses the median of recent nearby samples
   to reduce jitter. A focused button can also be activated with Space.
4. Move between the targets again. Use **Low** for finer control or **High**
   for more travel with less hand movement. Recalibrate if you move the
   camera or change where you sit. Calibration and controls last for the
   current dashboard session.

The lab reports index-tip tracking, pose classification, and hand-presence
confidence separately. Landmark 8 drives the cursor for any valid pose,
including an unclassified pose. The live diagnostic shows landmark availability,
model confidence, sample age, and any rejection reason. A pose can appear
in Vision Status while Gesture Lab is still waiting for a fingertip sample
from the approved session. Tracking reuses an oriented crop from the
last valid hand landmarks and falls back to a full-frame palm scan when that
crop loses the hand. Small movements are smoothed more strongly than large
ones, and all sensitivity settings can reach the calibrated edges.
The targets become selectable when Air Click is separately approved.

Before calibration, the cursor maps the full camera frame. After calibration,
movement beyond the selected corners stays at the corresponding canvas edge.
Use **Reset range** to restore full-frame mapping if the cursor stays against
an edge. Small movements can pass through the jitter filter after a brief
pause, while larger changes are applied immediately.
The coordinate readout shows **Raw** camera coordinates and **Mapped** canvas
targets on a 0–1 scale, then **Canvas** for the position of the rendered dot
in pixels. **FPS** counts sample-driven changes to the rendered dot in the
last second. It falls to zero while the dot is stationary. The readout is
local to Gesture Lab and clears when tracking is turned off.
The virtual cursor controls only the canvas and has no link to Windows
pointer, keyboard, or automation actions.

During **ACTIVE** tracking, the cursor follows the index tip. A missed
observation or a sample older than 850 ms changes the status to
**PAUSED - TRACKING LOST**, hides the cursor, and cancels pending clicks.
Both approvals remain valid for the current camera session. When fresh
observations span at least 120 ms of uninterrupted tracking, the cursor
resumes automatically. Air Click waits for a fresh released pinch before
it can arm again.

Click **Air Click ON** to disable Air Click while leaving Gesture Control
running. Turning **Gesture Control** off disables both controls. Escape, leaving
Gesture Lab, minimizing, closing the dashboard, and stopping the camera
also revoke both approvals. Fresh consent is required after a full stop.
Turning off the controls leaves the approved hand preview available under
**Camera** while capture is active. To close capture, use **Stop preview**.

Only the fingertip and hand-presence confidence are added to the existing
in-memory gesture stream, and only while cursor tracking is approved.
The same CPU models run in the camera worker. At idle the lab targets up to
12 fingertip updates per second while tracking and limits initial palm
search to six scans per second. It targets two hand updates per second
during concurrent heavy inference.
The lab does not transfer preview frames to Tk while its canvas is open.

The earlier injected-landmark benchmark delivered 5.5 canvas updates per
second. In a separate four-second synthetic worker benchmark, the real
ONNX stages ran on blank 640×480 frames and injected landmarks simulated
a continuously visible hand. The worker published 11.5 fingertip samples
per second at idle and 2.0 with the busy flag set. Process CPU time was
about 38% and 10% of one logical core, respectively. A paced full palm
and pose scan at 6.0 samples per second used about 54% of one logical core
in the same run. The worker benchmark opened no capture devices and did
not measure live detection accuracy or canvas latency.
Finger counting and pose labeling took about 0.18 ms per hand on synthetic
landmarks in a local CPU microbenchmark. They use the existing pose-model
output and add no model inference or capture work.

### Phase 7B Air Click

1. Start **Track hand**, enter **Gesture Lab**, and approve **Gesture Control**.
   You can leave your hand outside the frame during both approvals.
2. Click **Air Click OFF** and approve the separate prompt. Both controls stay
   approved in **WAITING FOR HAND** without an acquisition timeout. Show your
   hand and confirm the cyan cursor follows your index fingertip. Calibrate
   if needed, then spread your thumb and index finger until the pinch readout
   says **Ready**.
3. Place the cursor on a circle. Bring your thumb and index fingertips together
   and hold briefly. The cursor turns yellow. Keep the cursor on that circle and
   reopen your fingers. A successful click turns the cursor and circle green
   briefly and adds one to **Clicks**.
4. Hold a pinch to verify that the counter stays still until release. Pinch away
   from a circle or move off the circle before releasing to check that the
   counter stays unchanged. Remove your hand before releasing another pinch
   to verify cancellation.

The worker divides the 3D distance between landmarks 4 and 8 by the distance
from the wrist to the middle knuckle. Air Click treats a ratio at or below 0.23
as closed and a ratio at or above 0.34 as open. It debounces closure and
release for 120 ms each. Missing tracking, a sample gap over 320 ms, and
mapping or calibration changes cancel pending selections. After a cancellation
the fingers must open before another pinch can arm.

The pinch readout shows the size-normalized distance, state, and click count.
The existing readouts show tracking confidence and cursor FPS. Only the pinch
distance is added to the existing local fingertip sample after Air Click consent.
This adds no new dependency or model inference. A low update rate can prevent
a click from arming or completing.

Air Click starts off and switches off when Gesture Control ends. Approving
Air Click leaves the current Gesture Control session running. Its only action
is incrementing the Gesture Lab counter and highlighting a circle. Camera and
gesture permissions still apply independently.

### Phase 7C Swipe Control

1. Start **Track hand** and approve **Gesture Control** in Gesture Lab.
2. Click **Swipe Control OFF** and approve its separate prompt. Approval
   can be granted while **WAITING FOR HAND**. Air Click is optional.
3. Extend exactly the index and middle fingers. Hold them still until
   **Armed** appears, then move briskly in one direction. A left, right, up,
   or down swipe slides to the corresponding panel in a wrapping 3×3 grid.
   Keep your hand in frame and let it settle before the next swipe.
4. Check the direction, speed in frame fractions per second, count, hand pose
   confidence, and cooldown on the canvas. Try a diagonal move or remove your
   hand mid-gesture to verify that the panel stays put.

Swipe Control uses the existing landmark 8 coordinates and **Two fingers /
Victory** classification. It requires a stationary hold of 120 ms, then
at least 16% of the frame on a predominantly straight axis. Movement must
last 100–650 ms and average 0.45–3.5 frame fractions per second. After a
swipe, a 650 ms cooldown and another stationary hold prevent repeats.
Mirroring applies to horizontal motion. Frame gaps over 320 ms cancel
the candidate, so low update rates can prevent navigation.

With both controls approved, the two-finger pose and swipe cooldown block
Air Click. Air Click must see a fresh released pinch before it can arm
again. A tracking pause clears a partial swipe and keeps approval for the
current camera session. Turning off Swipe Control leaves Gesture Control
and Air Click available. Turning off Gesture Control or ending the session
revokes Swipe Control approval. Panels are local to Gesture Lab. Swipe
recognition uses CPU arithmetic on existing samples without extra models,
camera data, dependencies, or external input events.

### Phase 7D Grab & Drag

1. Start **Track hand**, enter Gesture Lab, and approve **Gesture Control**.
   Click **Grab & Drag OFF** and approve its separate prompt. It starts off
   each session and can be approved while **WAITING FOR HAND**.
2. Point with your index finger and hold the cursor over the cyan holographic
   cube, energy sphere, or floating information panel. Wait for **Selected**
   and a yellow outline.
3. Close your hand into a fist and hold briefly. When the object turns green,
   move your fist to drag it. The object follows the palm center with smoothing
   and a pulsing outline.
4. Open your palm and hold it briefly to release. The object stays at its new
   position, and **Drags** increases by one. Try removing your hand mid-drag.
   The object should return to its previous resting position, and returning
   with a closed fist should leave it there until you point and select again.

Selection and fist confirmation use a 120 ms hold. A release requires at
least three consecutive open-palm observations spanning at least 280 ms,
with the palm held steady. If tracking is lost before release is confirmed,
the object returns to its last committed position and the readout displays
**Drag cancelled - tracking lost**.
The readout shows the selected object, grab state, normalized object position,
completed drag count, and hand-pose confidence. A closing or held grab
reserves gesture input until release or cancellation. Air Click needs a
fresh released pinch and Swipe Control needs a fresh stationary hold
afterward. Turning off Grab & Drag leaves the other approved controls
available. Tracking loss cancels the drag and preserves consent for the
current camera session.

With consent, the worker adds the normalized centroid of the wrist and four
finger-base landmarks to the existing in-memory fingertip sample. This
uses the existing hand model and CPU. The canvas reuses its object shapes
and the existing display loop. All interaction stays inside Gesture Lab.

### Phase 7E gesture performance

Open **Settings → Gesture performance** to choose **Low**, **Balanced**,
**High**, or **Auto**. Auto starts with Balanced and uses Low when concurrent
inference is active or sustained hand inference is slow. These settings
change scheduling and preview transfer size. They keep the same camera
resolution request, model input sizes, confidence thresholds, and gesture
safety checks across all four modes.

| Mode | Camera loop FPS cap | Preview FPS cap | Preview width cap |
| --- | ---: | ---: | ---: |
| Low | 8 | 5 | 320 px |
| Balanced | 12 | 9 | 480 px |
| High | 15 | 15 | 640 px |
| Auto | 12 normally, 8 when inference is slow, 6 under pressure | 9, 5, or 4 respectively | 480 or 320 px |

Manual modes also reduce their caps under concurrent inference. Once a
hand is acquired with Gesture Control approved, each processed frame can
update landmarks. Searches for an absent hand stay throttled. A hidden
preview skips drawing and frame transfer. While the gesture cursor is on,
the face badge updates about once a second.

**Vision Status** reports camera frames read by the worker, valid hand
observations, Tk render updates, average hand inference time, camera-worker
CPU as a percentage of one logical core, and worker RAM as working set.
Render FPS measures preview paints when video is shown and cursor movement
paints in Gesture Lab with video hidden. A stationary cursor can show zero
render FPS even while tracking continues.

The Phase 7E benchmark used the same public prerecorded hand clip, installed
ONNX models, Tk Live Debug layout, and all gesture approvals before and
after the change. The camera source was mocked. The pressure row sets the
same scheduling flag used during concurrent inference. It does not run a
second model. Each row measured about eight seconds after warm-up.

| Workload | Camera FPS | Valid tip FPS | Tk preview FPS | Median hand inference | Median tip sample age at Tk | CPU (% of one core) | Peak RAM |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Normal, before | 10.87 | 9.87 | 7.50 | 38.0 ms | 95.4 ms | 89.4% | 168.6 MiB |
| Normal, after | 11.99 | 9.50 | 8.25 | 27.4 ms | 56.2 ms | 48.4% | 171.1 MiB |
| Pressure, before | 5.80 | 1.36 | 4.94 | 57.7 ms | 124.7 ms | 34.7% | 198.3 MiB |
| Pressure, after | 6.00 | 4.25 | 4.12 | 39.3 ms | 77.8 ms | 35.0% | 202.3 MiB |

CPU and RAM in this table cover the benchmark process, which runs Tk and
the camera worker in one process; RAM includes the clip. Peak RAM was
slightly higher after the change. Tip sample age starts after frame read
and excludes sensor latency. Results vary by scene and load. Physical
camera responsiveness and performance alongside real speech or language
inference remain to be measured.

## Phase 8A Live Conversation

1. Start the local Ollama server with the installed model. In the dashboard,
   choose your microphone and **Auto**, **English**, **Nepali**, or
   **Japanese**. Click **Start Conversation** and approve the microphone
   prompt for this session.
2. Speak when the dashboard says **Listening** and shows **MIC ON**.
   **Speech detected** confirms the endpoint detector heard you. Pauses
   shorter than about 1.35 seconds stay in the same utterance. Longer
   pauses can end a turn. Utterances that reach 30 seconds without an
   endpoint are discarded, with a prompt to pause and try again.
   Once speech starts, the detector uses a lower continuation threshold
   to keep quiet syllables. Speak at a comfortable volume.
3. The dashboard shows **Understanding**, **Thinking**, and **Speaking**
   as Whisper verifies and transcribes locally, Ollama generates an answer
   using recent conversation context, and an installed Windows voice
   reads it locally. The microphone is closed during transcription and
   before playback. Phase 8B screens input during playback for interruptions.
   A short **Paused** stage lets speaker echo fade before ordinary listening
   resumes. English, Nepali, and Japanese can all be transcribed and answered.
   When Windows lacks a matching offline voice, the reply stays in chat.
   Auto shows its language estimate in Activity. When verified speech has
   no transcript or the first estimate is unsupported, it can retry once
   in a plausible supported language. A strong unsupported estimate still
   prompts you to select a supported language.
4. Click **Stop Conversation** to close input and prevent further capture
   or playback. It closes a streamed Ollama reply immediately. Native Whisper
   work already in progress can finish without playing its result. The
   dashboard returns to **Standby**.
   Stop Live Conversation before running a separate typed command or using
   push-to-talk. An active camera preview and Gesture Lab remain available.

Live Conversation starts off and requires approval each time. It keeps a
bounded in-memory audio queue, a short pre-roll to retain the first syllables,
and one utterance. Audio is never saved or uploaded. The recognized text is
sent directly to the existing loopback-only conversation engine. Spoken text
and generated replies are never dispatched as app or Windows commands. The
existing local memory rules and bounded conversation history still apply.

The dashboard reports speech detection and Whisper, AI, voice, and total
latency. Total latency estimates the time from the last voiced block to the
end of playback, including endpoint silence. Whisper can stay warm across
turns with enough available RAM and the camera off. The nonstreaming local
conversation path unloads Ollama after each reply.

The local benchmark fed two SAPI-synthesized English utterances through the
endpoint detector, installed CPU INT8 Whisper, and the local Qwen 2.5 3B
provider. SAPI generated reply audio into memory. No microphone or speaker
device was exercised.

| Turn | Whisper | Ollama | SAPI synthesis to memory | Generated audio duration |
| --- | ---: | ---: | ---: | ---: |
| First, cold Whisper | 5,241 ms | 6,095 ms | 64 ms | 2.19 s |
| Follow-up, warm Whisper | 2,366 ms | 4,196 ms | 37 ms | 2.30 s |

The follow-up correctly doubled the prior answer. The benchmark process
working set was 382–387 MiB after these turns, excluding Ollama's separate
processes. English and Japanese SAPI voices were present on the test system.
Room noise, endpoint comfort, actual speaker playback, and device-specific
stop latency still need a consented live microphone test.

## Phase 8B natural real-time conversation

Live Conversation uses the existing localhost Ollama model and speaks each
complete sentence as it arrives. Speech keeps the matching Windows voice
and uses SAPI rate +1. Sentence splitting recognizes Japanese punctuation
and Nepali danda, and preserves common English abbreviations and decimals.
An unavailable offline voice leaves a text reply in chat.

Choose **Stop Speaking** or press **F8** while the dashboard has focus
to cancel the current reply and return to listening. Wait for **Speak Now**
before making the next request. **Stop Conversation** ends the session.
Settings offers **F9**, **Ctrl+Shift+S**, or **Disabled** for the shortcut.
The shortcut and acoustic interruption setting apply to the current app
run.

**Automatic acoustic interruption** is experimental and off by default.
When enabled in Settings, the app can screen the microphone during the
next reply. It compares incoming audio with speaker PCM and can keep
the open stream to collect an interruption. Room acoustics, speaker
volume, and microphone placement affect detection. If the monitor cannot
open the input, reply playback continues and **Stop Speaking** remains
available. Audio stays in memory and the conversation uses local services.

With the camera off and at least 4 GiB free, Whisper preloads while
listening, and Ollama can remain warm for 30 seconds. Under memory pressure
or with the camera running, Whisper loads on demand and Ollama unloads
after the reply. Both modes use the same Whisper model, local speech
verification, and quiet-speech rules. First audio in the dashboard is
when SAPI reports playback started. Voice time measures playback
separately, and the total includes the endpoint wait.

| Same synthesized English request | Cold path | Warm path |
| --- | ---: | ---: |
| Phase 8A Whisper decode | 4.80 s | 2.95 s |
| Phase 8B Whisper decode | 4.73 s | 2.67 s |
| Phase 8A full Ollama reply plus SAPI synthesis | 5.67 s | 5.67 s with Ollama unloaded |
| Phase 8B Ollama start to first playable sentence | 5.24 s | 1.39 s |
| Estimated Phase 8A last speech to first playable audio | 11.82 s | 9.96 s |
| Estimated Phase 8B last speech to first playable audio | 11.32 s | 5.41 s |

The estimate adds the 1.35-second endpoint pause, measured Whisper decode,
and time to PCM readiness. The Phase 8B warm path has both models warm.
Full generated audio duration varied from 6.93 to 9.20 seconds in the
streaming runs, versus 7.07 seconds for the baseline reply. Ollama produced
different text, so those durations do not isolate the change in voice
speed. The benchmark used synthetic input and in-memory SAPI synthesis.
Physical microphone, loudspeaker echo, and acoustic first-audio timing
require a separate consented test. The dashboard shows **Interrupted** and
**Resuming Listening** separately. Interruption time runs from the first
qualified input block to the return from the SAPI purge request. Listening
recovery runs from playback end or purge to the first new microphone
block. These are software timings. A temporary input-device conflict
triggers up to two reopen retries after ordinary playback.
In a paced synthetic check, the echo gate accepted an interruption after
210 ms and the simulated microphone delivered its first recovery block
after 391 ms. These measurements do not include physical device latency.

## Phase 2A conversation

Ask an ordinary question or use `/chat <message>` to send text to the local
conversation provider. Built-in commands take priority. Model replies are
displayed and use the existing voice settings. They cannot run commands.
Conversation replies follow the selected English, Nepali, or Japanese
language, or the input language when selection is automatic.

Double-click `start-aether.cmd` in File Explorer. You can also run it from a normal desktop PowerShell:

```powershell
& 'E:\AETHER-AI\start-aether.cmd'
```

The launcher shows progress and reuses a healthy local Ollama server that lists `qwen2.5:3b`.
If nothing is listening, it starts the workspace server with cloud features
disabled, binds it to `127.0.0.1:11434`, and uses the model store at
`E:\AETHER-AI\.models\ollama`. It retries temporary API failures while the
server starts. If Ollama stays unavailable, the dashboard opens with a
startup notice. Fixed-answer Academy lessons and workplace roleplay still
work. After correcting the issue, run `start-aether.cmd --server-only`, then
retry the model-backed activity in the open dashboard. Add
`--server-only` to check or start Ollama without opening the dashboard.
The server stays available after AETHER closes and unloads the model after
each request. AETHER requests `qwen2.5:3b`
on CPU with a 2,048-token context and a 160-token reply limit. Before local
chat it releases any loaded Whisper model, which reloads on the next voice
turn. Ollama releases Qwen after each reply. This reduces memory overlap at
the cost of loading the model again on each request. AETHER keeps its built-in
commands available if Ollama or the model is unavailable.

On the Ryzen 5 7530U test machine, a short CPU reply took about 4.6 seconds
with the model unloaded before the request. The synthetic voice-to-chat
test measured at least 2.27 GiB of available system RAM while Qwen ran
after Whisper was released. English follow-up context worked. Nepali
and Japanese replies were returned, but some test answers were inaccurate.

Each chat keeps up to three recent exchanges in memory, subject to a
600-character input and history budget per request. Type `/reset` to clear
session context. AETHER does not automatically switch to a cloud provider.
`/chat-cloud <message>` is available only if a cloud provider is supplied
to the command loop. It requires confirmation before sending that message
and recent cloud context. Phase 2A supplies no cloud service or API key.
The existing `/cloud` command controls text-to-speech separately. When
enabled, generated replies can be sent to that speech service.

## Phase 3A personal memory

| Command | Example |
| --- | --- |
| `/remember [category:] <text>` | `/remember goal: Learn conversational Japanese` |
| `/recall <search terms or #ID>` | `/recall Japanese` or `/recall #1` |
| `/memories [page]` | `/memories 2` |
| `/forget <ID>` | `/forget 1` |

Use the typed prompt for memory commands. Categories are `fact` (the
default), `preference`, `goal`, and `project`. Memory text can be English,
Nepali, or Japanese. AETHER asks for confirmation before saving or deleting.
Ordinary chat and voice transcripts are never automatically saved. Common
credential patterns are blocked. Avoid saving secrets or other sensitive data,
since the database is a normal, unencrypted local SQLite file.

The database is created on the first approved save at
`memory/data/memories.sqlite3` and survives app and PC restarts. Git ignores
the entire `memory/data/` directory. Local chat uses keyword overlap to retrieve
up to three relevant memories within a small context budget. Memory commands
stay on screen, and saved context is never automatically sent to cloud chat.
Once local chat uses a saved memory, its replies stay on-device for the rest
of that chat session, including speech output. `/reset` clears session context
without deleting saved memories. A confirmed deletion also clears local chat
context so the deleted fact is not carried forward by earlier replies.

## Phase 4A Windows automation

Type an action or say it after `/talk`. The same approved actions are
available in English, Nepali, and Japanese.

| Action | English | Nepali | Japanese |
| --- | --- | --- | --- |
| Open Chrome | Open Chrome | क्रोम खोल्नुहोस् | クロームを開いて |
| Open VS Code | Open VS Code | भिएस कोड खोल्नुहोस् | VS Codeを開いて |
| Open Calculator | Open Calculator | क्याल्कुलेटर खोल्नुहोस् | 電卓を開いて |
| Open Notepad | Open Notepad | नोटप्याड खोल्नुहोस् | メモ帳を開いて |
| Open File Explorer | Open File Explorer | फाइल एक्सप्लोरर खोल्नुहोस् | エクスプローラーを開いて |
| Open this project | Open the AETHER project folder | एथर परियोजनाको फोल्डर खोल्नुहोस् | AETHERのプロジェクトフォルダーを開いて |
| Report usage | System status | सिस्टमको स्थिति | システムの状態 |
| Capture screen | Take a screenshot | स्क्रिनसट लिनुहोस् | スクリーンショットを撮って |

The status report shows a short CPU sample, RAM usage, battery percentage,
and fixed-disk usage. Results stay in the terminal. Screenshot requests
always require typed confirmation before capturing the primary display.
BMP files are saved locally under `automation/data/screenshots/`, which
Git ignores.

Only complete, approved user requests can launch an action. `/chat` sends
text to the conversation provider, and AI replies never enter the action
dispatcher. App launches use fixed Windows executables and take no user
arguments. The project action opens only the AETHER directory. If Chrome
or VS Code is installed outside its usual Windows locations, AETHER reports
that the executable could not be found.

`Open my project`, `Please bring up calc`, and `Can you take a screenshot,
please?` are aliases for the same fixed actions. Screenshot aliases still
require typed confirmation.

## Phase 5A camera preview

Use `/camera list` to read Windows device names without opening a camera.
Use `/camera` to preview device 0, or `/camera 1` to try a different
OpenCV index. The Windows device list does not show OpenCV's index order.
AETHER requires typed confirmation every time a preview starts.

| Command | English | Nepali | Japanese |
| --- | --- | --- | --- |
| Start preview | Open the camera | क्यामेरा खोल्नुहोस् | カメラを開いて |
| List devices | List cameras | क्यामेराको सूची | カメラの一覧 |
| Stop preview | Stop the camera | क्यामेरा बन्द गर्नुहोस् | カメラを停止して |

Type the phrases directly or say them after `/talk`. The **AETHER Camera**
window shows the actual input resolution, measured preview FPS, and boxes
around detected faces. To stop, use `/camera stop`, press **Q** or **Esc**
in the preview, or close or minimize the window. Exiting AETHER also stops
its preview.

The preview uses the Windows GUI wheel `opencv-python==4.13.0.92` and the
bundled Haar face detector. It requests 640 × 480 at 15 FPS, uses one OpenCV
thread on CPU, and checks a downscaled grayscale frame every fifth frame.
Detection is for face presence only. Lighting, angles and occlusion affect
accuracy. Camera frames stay in memory and are never recorded, saved, or sent
to a cloud service. Chat replies cannot start a camera.

For a manual check, run the app, list devices, decline a preview once, then
start it again and confirm. Check the overlay and try stopping it from the
AETHER prompt. If activation fails, close other camera apps and check
**Windows Settings > Privacy & security > Camera** for desktop app access.

## Phase 5B object detection

Run `/vision` or `/vision objects` and confirm to start object detection on
camera index 0. The preview keeps face-presence boxes and adds labels,
confidence scores, and boxes for person, mobile phone, laptop, bottle, book,
and chair. It displays preview FPS and the last object inference latency.
Small or partly hidden objects can be missed, especially phones and books.

Use `/vision stop`, `/camera stop`, **Q**, or **Esc** to close the preview.
Stop any existing camera preview before switching modes. Both modes share
one camera session and always require fresh consent on startup. Speak
“Detect objects,” “वस्तु पहिचान सुरु गर्नुहोस्,” or “物体検出を開始して”
after `/talk` to request object detection by voice.

The detector uses the OpenCV Zoo NanoDet Plus 416 FP32 ONNX model
(3,800,954 bytes, Apache-2.0) with the existing OpenCV DNN CPU backend.
It runs every sixth preview frame and checks the weight file's SHA-256
before loading. No new Python packages are required.

- Model: [OpenCV Zoo NanoDet](https://huggingface.co/opencv/object_detection_nanodet)
- Weight file and checksum: [Published ONNX file](https://huggingface.co/opencv/object_detection_nanodet/blob/main/object_detection_nanodet_2022nov.onnx)
- License: [Apache-2.0](https://github.com/opencv/opencv_zoo/blob/main/models/object_detection_nanodet/LICENSE)

Weights live at `.models/vision/object_detection_nanodet_2022nov.onnx` in
the Git-ignored model directory. For a fresh installation, place the
published weight file there and verify that `Get-FileHash` reports
`4b82da9944b88577175ee23a459dce2e26e6e4be573def65b1055dc2d9720186`.

For a manual test, start `/vision objects`, approve the preview, and put
one well-lit object at a time in view. Check the label, confidence, and
latency, then stop the preview and check that the camera indicator turns
off. Frames are never recorded, saved, or sent to a cloud service.

## Phase 5C hand tracking

Use `/hand` and confirm to start tracking one hand. The preview displays
21 landmarks, the hand skeleton, and markers for the thumb, index, middle,
ring, and little fingertips. Green markers indicate extended fingers.
Either hand works, one at a time. Dashboard **Vision Status** lists the
extended fingers and a count from 0 to 5. The classifier recognizes closed
fist, one through four extended fingers, and five fingers as open palm.
Index alone is labeled **Pointing index finger**, and index plus middle
is labeled **Two fingers / Victory**. Pinch and thumbs up have their own
labels. Gesture Lab follows landmark 8 even when another finger is extended
or the index finger is folded. A label change does not interrupt the cursor.

Use `/hand stop`, **Q**, or **Esc** to close the preview. Stop any open camera
or object preview first. All three modes share the same camera session and
fresh consent is required each time. After `/talk`, you can also say “Start hand
tracking,” “हात ट्र्याकिङ सुरु गर्नुहोस्,” or “ハンドトラッキングを開始して.”

Windows Python 3.13 accepts the MediaPipe wheel, but its required contrib
OpenCV package shares the existing `cv2` namespace. AETHER instead uses the
OpenCV Zoo Apache-2.0 ONNX conversions of MediaPipe's palm detector and
21-point hand pose model. No new Python packages are needed. CPU inference
runs every third preview frame, with measured FPS and inference latency on
screen. The preview keeps the face-presence overlay.

For a fresh installation, put both published files in `.models/vision/`.
Their SHA-256 hashes are checked before loading.

| Model | Bytes | Published file and SHA-256 |
| --- | ---: | --- |
| Palm detector | 3,905,734 | [ONNX file and checksum](https://huggingface.co/opencv/palm_detection_mediapipe/blob/main/palm_detection_mediapipe_2023feb.onnx) |
| Hand landmarks | 4,099,621 | [ONNX file and checksum](https://huggingface.co/opencv/handpose_estimation_mediapipe/blob/main/handpose_estimation_mediapipe_2023feb.onnx) |

For a manual check, start `/hand`, approve, and keep one hand in view in
good light. Try the five poses individually and hold them briefly. For
pinch, bring your thumb and index fingertips together. Then run
`/hand stop` and check that the camera indicator turns off. Frames stay on
the device and are never recorded or saved.

## Phase 5D voice and vision

Start a camera mode by typing a command or speaking it after `/talk`. A
spoken start request still requires separate typed camera consent. The preview
stays open while you return to the terminal and use `/talk` again.

| Action | English | Nepali | Japanese |
| --- | --- | --- | --- |
| Open camera | Open camera | क्यामेरा खोल्नुहोस् | カメラを開いて |
| Close camera | Close camera | क्यामेरा बन्द गर्नुहोस् | カメラを閉じて |
| Detect objects | Detect objects | वस्तु पहिचान सुरु गर्नुहोस् | 物体を検出して |
| Describe detections | What can you see? | तपाईं के देख्नुहुन्छ? | 何が見えますか |
| Check face presence | Can you see me? | मलाई देख्न सक्नुहुन्छ? | 私が見えますか |
| Count people | How many people can you see? | कति जना देख्नुहुन्छ? | 何人見えますか |
| Start hand tracking | Start hand tracking | हात ट्र्याकिङ सुरु गर्नुहोस् | 手を追跡して |
| Check gesture | What gesture am I showing? | मैले कुन इशारा देखाइरहेको छु? | ジェスチャーは何ですか |
| Stop hand tracking | Stop hand tracking | हात ट्र्याकिङ बन्द गर्नुहोस् | ハンドトラッキングを停止して |

Vision replies use the active preview’s local detections and reject results
older than two seconds. People counting requires object mode, and gesture
queries require hand mode. Face presence can tell you that a face was detected.
It does not identify who is present. Switch between modes by stopping the
current preview first. Queries never turn the camera on.

English and Japanese vision replies use installed Windows voices. Nepali
vision replies are shown as text because the portable eSpeak runtime crashed.
AETHER does not launch that runtime. Vision replies always stay local,
including when the separate online voice option is enabled.

To test, open object mode and hold up a well-lit object. Type or say
“What can you see?” and compare the reply to the overlay. Stop the preview,
then ask again to verify it reports that the camera is off. Repeat in hand
mode with a gesture. No photos or video are saved.

## Phase 5E diagnostics and resource use

Type `/help` for the command list or `/diagnostics` for CPU load, available
RAM, local Ollama and Whisper status, the selected microphone and its consent
status, the camera worker and detection freshness, and active Python
background threads. Diagnostics reads device metadata and Ollama's localhost
status endpoints. It does not start a model or open a capture stream.

The microphone uses a bounded in-memory buffer. If the device stops sending
audio, AETHER closes the capture and asks you to check `/mic` and retry.
Silence and rejected noise are filtered before Whisper loads. Whisper uses
CPU INT8 with four compute threads and one worker. It is released before
local chat, before an approved camera start, after a voice turn during a
preview, and on exit. With no preview open, successive voice-only turns can
reuse it. Ollama still unloads Qwen after each reply. eSpeak NG stays disabled.

Camera start and stop are serialized. Closing the preview clears its
metadata, closes the worker pipe, and reaps the reader before allowing a
replacement. Vision queries still discard detections older than two seconds.
The local preview and microphone retain their separate consent prompts.

One before-and-after run on the Ryzen laptop used synthetic speech and
640 × 480 frames with the installed models. These times vary with system
load. The hand test measured the palm rejection path on a blank frame.

| Workload | Before | After |
| --- | ---: | ---: |
| Cold silent microphone clip | 1.53 s | ~0.001 s |
| Cold speech | 6.47 s | 7.12 s |
| Warm speech | 4.15 s | 4.26 s |
| 10 object inference passes | 0.81 s | 0.85 s |
| 10 blank hand-mode passes | 0.48 s | 0.63 s |
| Object detection alongside cold Whisper | 5.43 s | 5.63 s |
| Short Ollama turn | 5.10 s | 5.03 s |
| Object detection alongside Ollama | 6.22 s | 5.60 s |

The cold-silence benchmark process peaked at roughly 704 MiB before and
77 MiB after. Live capture performance can differ from synthetic input.
The camera benchmark did not exercise the physical capture driver.

For Phase 6, a GUI can render the immutable `Diagnostics` and
`VisionSnapshot` values. Keep device and model work off the GUI thread and
serialize user commands and consent in a controller that owns one
`CameraSession`. The terminal remains the current frontend.

## Get started on Windows

From PowerShell, open the project folder and create the virtual environment:

```powershell
Set-Location E:\AETHER-AI
python --version
python -m venv .venv
```

The setup was verified with Python 3.13.17. Use the virtual environment's
Python directly so PowerShell activation is optional:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

A successful run prints `System initialized successfully!`.

## Try the commands

| Language | Greet | Local time | Current date | Identity | Exit |
| --- | --- | --- | --- | --- | --- |
| Nepali | नमस्ते | अहिले कति बज्यो | आज कति गते हो | तपाईं को हुनुहुन्छ | बन्द गर |
| English | hello | what time it is | what's today's date | who are you | stop |
| Japanese | こんにちは | 今何時ですか | 今日は何日ですか | 名前は何ですか | 終了して |

Type a phrase at the prompt, or speak it using `/talk`. AETHER accepts common
variations and ignores capitalization and punctuation. It uses your computer's
local clock and shows Gregorian dates in all three languages. To confirm a
spoken exit, type **yes**, **हो**, or **はい** as prompted. Press Enter without
typing anything to cancel. A typed exit command closes AETHER immediately.
To run only the original startup greeting, use
`.\.venv\Scripts\python.exe main.py --startup-only`.

Run the automated intent and command-loop tests from the project folder:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Optional microphone setup

Voice recognition uses the multilingual faster-whisper small model with
INT8 inference on your CPU.
Installing the Python libraries does not download it. If you choose to download
the model (roughly 486 MB), run this from the project folder:

```powershell
.\.venv\Scripts\hf.exe download Systran/faster-whisper-small --local-dir .models/faster-whisper-small
```

1. In **Windows Settings > Privacy & security > Microphone**, allow microphone
   access and access for desktop apps. Select your microphone as the default
   input under **System > Sound**.
2. Run AETHER in a focused PowerShell or VS Code terminal. Type `/talk` and
   press Enter. The first time, confirm permission for this session.
3. Speak after **Recording** appears. Press Space to stop, or let recording
   end automatically after 10 seconds. The countdown and input level update
   during recording. In dBFS, values closer to zero indicate a louder signal.
   AETHER reports the average and peak levels, flags full-scale input, and
   skips transcription when a clip is too quiet or contains no detected speech.
   Use `/talk` again for each new clip.

Use `/mic` to list input devices. Choose one for the current session with
`/mic use 4` (replace `4` with the listed device number) or return to the
Windows default with `/mic default`. Check the list again after reconnecting
a headset, since Windows can change device numbers.

Run `/mic test` for a four-second level check. Grant microphone permission
if prompted, stay quiet for the first second, then speak at your normal
volume when prompted. The test reports ambient level, speaking level and peak
and does not transcribe the clip. If the readings are close, move nearer the
mic or try a quieter input. If peaks approach 0 dBFS, lower the Windows input
volume. Then use `/talk`, wait for **Recording**, speak one command and press
Space to stop.

AETHER reduces very low-frequency rumble and adjusts input level within
limits before speech detection. Silent and steady-noise clips are skipped.
Speech detection can still miss very faint voices or mistake speech-like
background sounds for speech. Use the level check, a quieter room, manual
language selection, or typed input if needed.

Use `/language` to see the current speech recognition setting. The default
`/language auto` detects the spoken language. Use `/language en`,
`/language ne`, or `/language ja` to select a language for this session.
Typed commands continue to use the language of the text.

By default AETHER asks you to repeat uncertain speech. Use
`/transcript confirm` to review a usable but uncertain transcript before it
reaches a command or a reply. Approving it sends the displayed wording as
written. If a clip is incomplete or has no usable transcript, AETHER still
asks for a repeat. Use `/transcript repeat` to restore the default.

Phase 8C.3 enables multilingual decoding in Auto mode for push-to-talk and
continuous listening. Auto evaluates each turn independently, and Whisper can
re-evaluate the language at decode-window boundaries. Auto can open a second
window at a clear clause pause. A single utterance can
contain words from several languages, with one primary language used for reply
routing. Manual selection keeps recognition in the chosen language. The live
endpoint keeps its 1.35-second pause and ignores isolated 30 ms level spikes
during that pause. See the [Phase 8C.3 evaluation](docs/phase-8c3.md) and
[development roadmap](docs/roadmap.md).

Microphone clips are processed locally in memory and are never saved to disk
or uploaded by AETHER. If the model or microphone is unavailable, keep typing
commands at the prompt. Short phrases can be misidentified. Try a fuller
phrase such as “what time is it” or use the typed equivalent.

## Optional online voices

Type `/cloud` and confirm to send AETHER's reply text to Microsoft Edge's
speech service. This requires internet access. Microphone recordings and
recognized transcripts stay local, and generated audio is played from memory.
AETHER checks the live catalog for Nepali (ne-NP), English (en-US), and
Japanese (ja-JP) before choosing voices. Type `/cloud` again to disable them.
If a voice or the connection is unavailable, the reply still appears on
screen. English can also use the offline Windows voice.

## Run and debug in VS Code

Open the project folder with `code .`. With the Microsoft Python and Python
Debugger extensions installed, press **F5** and choose **AETHER AI** if prompted.
The launch configuration runs `main.py` from the project root using `.venv`.
If VS Code already remembers a different interpreter for the workspace, run
**Python: Select Interpreter** and choose `.venv\Scripts\python.exe`.

## Planned architecture

| Directory | Responsibility |
| --- | --- |
| `voice/` | Record push-to-talk audio, transcribe it locally, and speak responses. |
| `core/` | Match supported commands and format localized replies. |
| `memory/` | Retrieve and store assistant context. Keep local data under `memory/data/`. |
| `automation/` | Execute supported desktop actions through explicit handlers. |
| `interface/` | Present assistant status and responses, with room for a future 3D frontend. |
| `assets/` | Hold shared visual and audio assets. |

