# Phase 8C.3 · Multilingual intelligence and noise handling

## Checkpoint

The workspace had no accessible Git repository metadata. The pre-change ZIP
`checkpoints/aether-phase-8c2-before-8c3.zip` contains 68 source and project
files. ZIP integrity and every entry's SHA-256 were verified against
`CHECKPOINT.json`. The checkpoint excludes the model cache, environment,
logs, and personal memory database.

Archive SHA-256
`e423be39161820595a725ae69184809c64fd80fb60244c33710bd1dcf517995b`.

## Software verification

Phase 8C.2 discovered 182 tests, with 149 passing and 33 skipped. Phase 8C.3
discovered 185, with 152 passing and 33 skipped. Skips cover desktop-dependent
and optional-model checks.

| Scripted input | Phase 8C.2 endpoint | Phase 8C.3 endpoint |
| --- | ---: | ---: |
| Quiet after speech | 1,350 ms | 1,350 ms |
| One 30 ms click 900 ms into the pause | 2,280 ms | 1,350 ms |

Two consecutive audible blocks extend the turn. Regression tests also cover
brief sentence pauses, quiet continuation, the barge-in handoff, playback
cancellation, and listening recovery. Room acoustics and the physical
speaker-to-microphone path still require validation.

## Recognition and mixed-language conversation

Run `.\.venv\Scripts\python.exe scripts\benchmark_phase8c3.py` to measure
normalized character error rate on 13 utterances in clean audio and with seeded
15 dB additive white noise. The script uses the existing eSpeak NG runtime
and Whisper small CPU INT8. It synthesizes and processes audio in memory.
Japanese text is synthesized from kana readings to avoid eSpeak spelling out
kanji. The benchmark compares the transcript to the written reference, so
different valid spellings and numeral forms can raise character error rate.

The prompts cover English, Nepali, Japanese N5–N1 examples, formal Japanese,
Keigo, Kansai wording, an intentionally ungrammatical learner example, and
Japanese–English and Nepali–English switches. The Japanese voice produces
synthetic standard pronunciation. Kansai wording and learner grammar can be
exercised here, while Kansai prosody, learner accent, hesitations, and recognition
across multiple human speakers require consented human samples.

| Sample | 8C.3 Auto, clean / noisy | 8C.2 error, clean / noisy | 8C.3 error, clean / noisy |
| --- | --- | --- | --- |
| English | en / en | 0% / 0% | 0% / 0% |
| Nepali | en / en | 152% / 113% | 100% / 113% |
| Japanese N5 | ja / ja | 89% / 100% | 89% / 100% |
| Japanese N4 | ja / ja | 46% / 46% | 46% / 46% |
| Japanese N3 | ja / ja | 30% / 25% | 30% / 25% |
| Japanese N2 | ja / ja | 33% / 21% | 25% / 21% |
| Japanese N1 | ja / ja | 28% / 25% | 28% / 25% |
| Formal Japanese | ja / ja | 57% / 48% | 57% / 62% |
| Keigo | ja / ja | 28% / 28% | 28% / 28% |
| Kansai wording | ja / ja | 47% / 47% | 47% / 47% |
| Learner grammar | ja / ja | 62% / 46% | 54% / 46% |
| Japanese to English | en / en | 37% / 23% | 0% / 9% |
| Nepali to English | en / en | 33% / 44% | 42% / 36% |

Japanese-to-English retained both clauses in each condition, with errors in
the noisy English clause. Nepali Auto misclassified the standalone sample
in both conditions and missed the Nepali clause in both mixed samples.
Standalone Japanese results varied, including a regression on noisy formal
Japanese. Character error can exceed 100% when insertions outnumber the
reference characters.

The 8C.3 run took 5.75 seconds cold and had a warm median of 4.74 seconds per
utterance, including VAD and decoding. Observed peak Python working set was
733 MiB. These are measurements for the standalone benchmark with the
existing four-thread CPU configuration. The baseline shared CPU with another
benchmark for part of its run, so the timings do not establish a speedup.

Auto enables Whisper's multilingual decoding and re-estimates language at
decode windows. When VAD finds a sufficiently long pause with speech on both
sides, Auto can open one additional window so each clause gets an independent
language estimate. A short switch within one window can still be missed. The
initial language estimate routes the reply. Push-to-talk now shares the
bounded recognition retry used by live conversation. The local conversation
prompt carries context across turns, preserves quoted language, and asks for
clarification when learner or regional phrasing is ambiguous.

## Offline Nepali output

The existing portable eSpeak NG runtime listed `ne` and returned valid
22.05 kHz PCM for Nepali text via standard output. Three runs of a short
greeting took 162–200 ms and produced 0.77 seconds of audio. This tested
subprocess startup and synthesis, with playback and intelligibility still
pending. Previous portable playback problems are noted in the voice code.
The investigation used the existing runtime and kept the app's voice paths
as configured. [eSpeak NG language list](https://github.com/espeak-ng/espeak-ng/blob/master/docs/languages.md)

## Validation before the next phase

An approved, local-only English microphone trial reached the device but produced
no completed utterance. The default MME stream failed to open, and two WDM-KS
alternatives opened but timed out. A short signal check found zero-valued
input on one alternative and a low ambient level on the other. This leaves
recognition, live endpoint latency, and interruption recovery unmeasured on
the physical device. The separate Nepali eSpeak NG playback call completed
through the default output device. Audible delivery and intelligibility
require the listener's confirmation. Audio was processed in memory.

The follow-up confirmed that Windows Audio and Audio Endpoint Builder were
running. The signed-in account allowed microphone access for desktop apps.
The earlier default-input failure reproduced under the restricted execution
account. In the signed-in session, the same AMD microphone opened in 16-bit
mono and stereo at 44.1 kHz. The WASAPI input also opened at 48 kHz. These
checks closed the streams without starting capture.

The follow-up plays cues as stereo on the default Realtek speaker at its
44.1 kHz rate. It uses two longer high tones to start and one low tone to end.
Both cue patterns and two Nepali speech samples completed through the output
API. Nepali speech was rendered at 175 and 135 words per minute in memory.
The listener reported difficulty understanding the earlier sample. The
audibility of the revised cues and the intelligibility of the slower sample
still need listener confirmation.

`scripts/check_audio_phase8c3.py` provides a visible speaker check, a
microphone level check, and individual English, Nepali, and Japanese
recognition checks. Each test starts from an on-screen button. Run microphone
checks only after the speaker check and explicit capture consent.

The approved guided run completed in the signed-in session using the default
AMD microphone at 44.1 kHz mono. During the level check, median ambient RMS
was −96.7 dBFS, maximum speech-window RMS was −67.6 dBFS, and the peak was
−48.7 dBFS. These values describe that trial. The stream delivered samples
but the measured speech signal was low.

| Physical trial | Auto estimate | Character error | Reported endpoint |
| --- | --- | ---: | ---: |
| English | en (72%) | 100% | 1,350 ms |
| Nepali | ne (41%) | 48% | 1,350 ms |
| Japanese | ja (95%) | 0% | 1,350 ms |

Auto selected the expected language for all three individual phrases.
Japanese matched its reference after normalization. English and Nepali need
repeat trials. Endpoint values come from the detector's own silence interval.
The run did not measure endpoint latency against independently annotated
speech, room-noise suppression, interruptions, or recovery. Microphone clips
were processed in memory and were never saved or uploaded.

### Quiet microphone optimization

Windows Core Audio reported the same built-in AMD array for the console,
multimedia, and communications roles. The capture endpoint had two channels,
was unmuted, and was set to 94.1% (+21.2 dB). No device level, selection, or
system setting was changed. This rules out a low Windows level setting as an
explanation for the earlier trial. The source of the low recorded signal has
yet to be established. A physical comparison of mono and stereo levels across
MME and WASAPI would help distinguish the capture path from other causes.

The live detector now enables a quieter onset threshold only after observing
300 ms of very quiet room audio. The quieter path requires four consecutive
above-floor blocks with changing levels. The normal onset path still works
without that calibration. PCM goes to the existing Silero speech verification
and then Whisper. The existing gain cap of +20 dB, peak headroom target, and
playback echo screening are retained.

| Simulated level sequence | Before, completed utterances | After, completed utterances |
| --- | ---: | ---: |
| Silence | 0 | 0 |
| Modulated speech, approximately −71 to −68 dBFS RMS | 0 | 1 |
| Steady quiet fan proxy | 0 | 0 |
| Normal-level speech | 1 | 1 |
| Isolated click | 0 | 0 |

The signed-in desktop run passed all 185 existing regression tests, including
the 33 checks that previously skipped. The two new quiet-detector tests also
passed, for 187 passing tests with zero skips. The AETHER checkpoint SHA-256
was verified again. The extended guided check has two phrases per language
in switching order, followed by Japanese–English and Nepali–English phrases.
Physical before-and-after capture for this change, steady room noise, barge-in,
and listening recovery require fresh consent.

### Final guided validation attempt

With fresh consent, the default 44.1 kHz mono input reported −96.7 dBFS
ambient RMS, −24.8 dBFS maximum speech-window RMS, and −17.0 dBFS peak.
The earlier trial measured −96.7, −67.6, and −48.7 dBFS respectively.
The new raw peak was 31.7 dB higher. These are separate physical takes,
so the difference does not isolate a cause or establish an algorithmic
gain change.

| Same physical reference | Earlier character error | Latest character error | Latest language result |
| --- | ---: | ---: | --- |
| English | 100% | 75% | en (69%) |
| Nepali | 48% | 65% | Initial hi (54%), then ne after retry |
| Japanese | 0% | 0% | ja (91%) |

The resumed session retained the earlier English and Nepali results.

| Resumed physical trial | Auto estimate | Character error |
| --- | --- | ---: |
| Second English phrase, following Japanese | ja (75%) | 89% |
| Second Nepali phrase | ne (82%) | 22% |
| Second Japanese phrase | ja (96%) | 0% |
| Japanese to English | en (49%) | 34% |
| Nepali to English | en (52%) | 58% |
| Formal Japanese | ja (87%) on retry | 24% |
| Japanese Keigo | ja (87%) | 44% |
| Kansai wording | bo (12%) | 100% |
| Learner grammar | ja (94%) | 146% |
| English with speaker noise | Initial hi (27%), then en after retry | 11% |

The first formal Japanese capture timed out. Every completed recognition
clip in the table reported a 1,350 ms endpoint.
The mixed-speech character error measures the full transcript and does
not establish whether both clauses survived. The background-noise trial
produced no endpoint during three seconds of noise alone. Its English
reference was the same one that scored 75% error in the separate quiet take.
Different spoken takes prevent attributing that change to background noise.

Speaking during the deterministic AETHER playback did not stop it.
An input stream reopened automatically 735 ms after playback, and the
follow-up was labeled English (69%) with 156% character error. Listening
reopened, while effective recovery of the spoken follow-up was unverified.
The listener rated both Nepali playback speeds (175 and 135 words per minute)
as clear for the tested sentence, compared with difficulty understanding
the earlier sample.

The signed-in desktop regression rerun passed 187 tests with zero skips.
Phase 8C.3 remains open because switching, mixed speech, and interruption
did not validate reliably. The pre-change checkpoint is preserved, and
no audio was saved or uploaded.

### Stabilization

The pre-stabilization ZIP contains 72 project files, including the complete
187-test baseline. Its manifest records 187 passes and zero skips. ZIP integrity
and every SHA-256 entry were verified against the workspace before edits.
Archive SHA-256 is
`9fcfd5ccc150b63dff6c71c937ae2e5552a395509e1a58e0496590971653728e`.

The capture and VAD path delivered bounded audio in the physical trials.
The prior raw level varied between takes, and the stronger take still produced
misclassifications. The decoder could accept weak or repetitive segments and
replace an unsupported Auto result with an English guess on weak evidence.
It now rejects highly repetitive segments, sufficiently weak scores, and
segments timed entirely outside verified speech. A weak Auto result can
receive one alternate decode if the acoustic posterior supports it. The
replacement must have compatible script evidence and, for a weak supported
result, a better decoder score. An unresolved weak script conflict can
produce an empty result. Script evidence is coarse. Devanagari does not
distinguish Nepali from Hindi, and Latin letters alone do not establish
English. There is no grammar rewrite after decoding. Whisper itself can
still omit, alter, or correct spoken words.

The Phase 8B final archive matched the pre-stabilization playback and echo
gate source. Its real-time turn logic differed only in the later speech-end
timestamp calculation. A callback gap over 70 ms used to reset a candidate
even when audio was contiguous. With one simulated 190 ms gap, Phase 8B
retained zero interruption blocks and stabilization retained all seven.
Both versions produced zero false interruptions across 341 echo-only blocks.
Screening averaged about 0.28 ms per block in both runs. The updated gate
allows gaps up to 250 ms within a bounded candidate and still resets on
overflow or longer stalls. Lost interruption buffers now fall back to a
fresh listener after cancellation. Echo correlation and its thresholds
were retained. The observed physical failure has yet to be attributed to
callback jitter. The physical harness can now report block counts, echo
rejections, candidate length, and timing resets without retaining audio.

The signed-in desktop suite passed all 192 tests with zero skips. The five
new tests cover unreliable-segment rejection, weak-language retry with learner
wording preserved, unsupported-language promotion, callback jitter, and
interruption buffer loss.

Eight unseen in-memory eSpeak samples were decoded by the archived listener
and the current listener using the same warm Whisper instance.
`scripts/benchmark_stabilization.py` reproduces the comparison. Japanese
references use kana readings, so ordinary kanji conversion contributes to
the error rate. The explicit decode uses the correct selected language and
its language label by construction.

| Sample | Auto before | Auto after | Explicit after |
| --- | ---: | ---: | ---: |
| English A | 0% | 0% | 0% |
| English B, intentional grammar mistake | 0% | 0% | 0% |
| Nepali A | 147% (km) | 147% (km) | 73% |
| Nepali B | 126% (en) | 126% (en) | 43% |
| Japanese formal wording | 61% | 61% | 61% |
| Japanese learner grammar | 56% | 56% | 56% |
| Japanese–English | 11% | 11% | — |
| Nepali–English | 78% | 47% | — |

The Nepali–English result improved numerically because the unreliable
rendering of the Nepali clause was dropped. The Nepali clause was still
lost. English learner wording was reproduced verbatim. Japanese output
retained the deliberately malformed verb ending in this synthetic example,
while other words differed from the reference. These samples establish
neither human accent coverage nor reliable classification of an actual
learner's mistakes.

The final benchmark measured median warm decode times of 4.92 s before
and 4.84 s after in Auto, and 2.17 s with explicit selection. Peak process
working set was 703 MiB for the combined benchmark. These measurements
use the existing CPU model and do not establish a speedup. A desktop
regression run shared CPU for part of the benchmark.

### Physical stabilization validation

The signed-in Windows session ran eight unseen references through the
default built-in microphone at 44.1 kHz mono. Each single-language trial
used the identical in-memory PCM for Auto and explicit decoding. Auto
selected the expected language on all six standalone trials in the
sequence English → Nepali → Japanese → English → Nepali → Japanese.

| Physical reference | Auto / explicit character error | Auto / explicit wall time | Auto / explicit process CPU time | Clip RMS / peak |
| --- | ---: | ---: | ---: | ---: |
| English conversation | 3% / 3% | 4.63 / 1.77 s | 17.25 / 7.00 s | −33.0 / −12.6 dBFS |
| Nepali conversation 1 | 50% / 50% | 3.98 / 2.06 s | 15.77 / 8.14 s | −31.2 / −13.1 dBFS |
| Japanese conversation | 0% / 0% | 3.95 / 2.04 s | 15.72 / 8.06 s | −32.9 / −13.9 dBFS |
| English deliberate grammar mistake | 0% / 0% | 3.81 / 1.89 s | 15.09 / 7.64 s | −31.7 / −8.7 dBFS |
| Nepali conversation 2 | 48% / 48% | 10.79 / 8.08 s | 42.78 / 32.41 s | −33.8 / −15.2 dBFS |
| Japanese deliberate grammar mistake | 21% / 21% | 3.97 / 1.96 s | 15.61 / 7.98 s | −33.2 / −13.7 dBFS |
| Japanese–English | 0% / — | 5.97 s / — | 23.56 s / — | −34.6 / −13.4 dBFS |
| Nepali–English | 24% / — | 5.62 s / — | 22.27 s / — | −33.5 / −12.0 dBFS |

Japanese–English matched both clauses after the initial Auto result retried
in Japanese. Nepali–English retained both clauses, with 47% error on the
Nepali clause and 0% on the English clause. Approximate clause scores split
at the start of Latin letters. All eight clips reported a 1,350 ms endpoint.
Python peak working set was 745 MiB. CPU time sums work across threads.
These utterances differ from the previous physical set. They verify the
observed switches and mixed clauses in this run without isolating an
accuracy gain. The signed-in automated suite passed all 192 tests.

The physical echo-only trial completed 7.99 s of playback with no false
interruption and no endpoint in the following four seconds. Listening
reopened after 553 ms. The gate screened 260 blocks, rejected 26 as echo or
startup guard, and saw five qualifying blocks with a longest run of four.
Python used 0.53 CPU seconds over 12.75 s, with 104 MiB peak working set.

The live Qwen 2.5 3B trial cancelled playback 347 ms after qualifying onset.
The tracked Ollama stream was still active when cancellation reached the
client. That confirms cancellation of the active loopback stream, while
server compute stop latency was not independently timed. The open
microphone delivered continuation after 137 ms. The gate screened 76 blocks
with eight qualifying and a longest run of seven. The interrupted request
was labeled English with 69% character error. Ollama's answer included 42
and began playing. After the answer, listening reopened in 554 ms.
The recovery question was labeled English with 47% character error.
The live trial took 37.06 s wall time with 42.00 Python CPU seconds and
776 MiB peak Python working set. These CPU and RAM values exclude Ollama
and its inference runner. The prior physical trial missed the interruption
and reopened listening in 735 ms. Its prompt and follow-up differed.

The tests used local loopback inference with cloud disabled. Microphone
audio stayed in memory. Reliable preservation of interrupted requests and
consistent Nepali transcription remain open.

### Final refinement

The pre-refinement ZIP contains 73 project files, including the complete
192-test baseline, and excludes personal audio and data. All entries and the
ZIP structure were verified against the workspace before editing.
Archive SHA-256 is
`539a3df53743d0d84aa88c3ebd1eb61ffdb260a24a60920dd597ea682243c2fb`.

Four fresh synthetic Nepali references were decoded directly with the
same local Whisper small CPU INT8 model. The test used the same phrase
audio for every configuration. These figures characterize a controlled
comparison and do not estimate accuracy for human conversation. Direct
decode exposed repetition before the application's rejection filters.

| Decode configuration | Median character error | Median wall | Median Python CPU |
| --- | ---: | ---: | ---: |
| Auto, beam 1 | 198% | 5.27 s | 21.03 s |
| Nepali, beam 1 | 59% | 2.33 s | 9.33 s |
| Nepali, beam 3 | 61% | 2.93 s | 11.60 s |
| Nepali, beam 5 | 462% | 8.45 s | 33.84 s |
| Nepali, raw amplitude and beam 3 | 60% | 2.61 s | 10.63 s |
| Nepali, additional VAD segmentation and beam 3 | 212% | 5.11 s | 20.38 s |

Auto chose the wrong language on all four synthetic references.
Explicit Nepali beam 1 was the strongest median result and remains the
explicit first decode. Larger beams and extra segmentation produced
repetitive output on some inputs. Raw amplitude helped some individual
phrases but did not improve the overall median. Combined with the two
physical Nepali samples that returned 48–50% character error in both
modes, this shows no repeatable accuracy improvement from the settings
tested. It does not establish the accuracy ceiling for other speakers.
There is no new fixed vocabulary, prompt text, or phrase substitution.

The Nepali sweep used 703 MiB peak Python working set and 10.38 GiB
maximum sampled total RAM. Average whole-system CPU was 44%, with the
desktop regression run overlapping part of the sweep. A separate
cold software-only run from synthetic PCM through Whisper, existing
local Qwen 2.5 3B, and in-memory SAPI output took 9.06 s. The stages
took 4.56 s for Whisper, 4.43 s for Whisper unload plus Ollama, and
0.06 s for SAPI. The answer included the expected value. Whole-system
CPU averaged 40% and sampled RAM rose from 9.82 to 11.80 GiB, including
Ollama and other system activity. Python used 17.73 CPU seconds and
732 MiB peak working set. No microphone or speaker was opened.

The interruption buffer previously discarded leading weak speech and
replaced weak blocks within an otherwise accepted candidate with zeros.
It now retains up to 90 ms of leading non-echo context and keeps those
internal weak blocks. Echo matches still clear the candidate and weak
blocks do not count toward cancellation. In a paired synthetic test, both
versions cancelled on the same block. Only the new version retained the
weak opening and internal blocks. This confirms buffer loss in the
controlled case. It does not establish the cause of every error in the
physical interruption or the follow-up. The next physical check reports
complete normalized request match separately from whether the answer
contains the expected value.

With two verified speech windows, Auto now asks for a repeat if reliable
decoded timing does not cover both. A supported partial result no longer
starts an extra same-mode retry or reaches commands and conversation as
a complete utterance. A plausible alternate remains available after an
unsupported language estimate. This is an uncertainty check based on
acoustics and timing. It cannot determine whether an accepted wording
reflects a learner mistake. Accepted wording still goes through without
grammar rewriting.

In a paired synthetic check, Japanese–English stayed at 11% character
error (5.48 s before and 5.40 s after). Nepali–English previously returned
only English (47% full-reference error in 5.56 s). It now requested a
repeat without returning a transcript (5.54 s). The standalone Japanese
learner sample stayed at 56%. This verifies selective abstention, while
recovery of the difficult clause remains unproven.

The signed-in desktop suite passed all 195 tests with zero skips,
including 192 original tests and three focused regressions. Updated
physical timing and complete request accuracy remain pending fresh
microphone consent.

### Targeted physical retest

All 195 signed-in regression tests passed in 12.05 s with zero skips.
The echo-only physical control played for 7.99 s with no false interruption
and no endpoint in the next four seconds. Listening reopened in 540 ms.

| Live interruption reference | Cancellation | Automatic recovery | Follow-up character error | Whole-system CPU / sampled RAM |
| --- | --- | ---: | ---: | ---: |
| Please calculate nine plus fourteen | Missed, longest run 5 of 7 | 558 ms | 47% | 15% / 11.73 GiB |
| Tell me the answer to six times eight | Missed, longest run 5 of 7 | 561 ms | 77% | 17% / 11.98 GiB |

The two live tests took 51.97 s and 50.43 s wall time, with 19.17 and 23.47
Python CPU seconds and 753 MiB peak Python working set in both. Ollama
finished the initial streams normally. Neither attempt produced an
interruption prefix, so opening-word preservation, full interrupted-request
accuracy, and answer correctness could not be measured against the earlier
69% character error. The gate reported zero callback-gap resets in both
trials. It saw 13 and 25 qualifying blocks overall, with longest runs of
five. That identifies the immediate reason cancellation did not trigger.
It does not establish whether echo masking, qualification level, or a
different speech pattern broke those runs.

| Recognition reference | Physical result | Wall / Python CPU | Raw peak |
| --- | --- | ---: | ---: |
| Japanese–English | Initial capture timed out. Retry estimated Bengali and asked for a repeat without returning a transcript. | 7.52 / 28.52 s | −12.7 dBFS |
| Nepali–English | Auto English, 62% overall character error. Both clauses were not reliably recovered. | 3.67 / 14.59 s | −8.8 dBFS |
| Deliberately unclear Nepali first clause | Auto Nepali after retry, 81% overall error. An unreliable transcript was returned without a repeat prompt. | 10.20 / 40.70 s | −8.7 dBFS |
| English deliberate grammar errors, first take | 33% character error in Auto and explicit English. | 3.67 / 14.47 s Auto | −14.4 dBFS |
| English deliberate grammar errors, second take | Both deliberate grammar forms survived in Auto and explicit English. Both scored 14% overall. | 3.58 / 14.16 s Auto, 1.81 / 7.34 s explicit | −14.6 dBFS |

All completed recognition captures reported a 1,350 ms endpoint. These
physical checks confirm that repeat handling can activate, while it failed
on the deliberately unclear reference. The comparison tool stops at
transcription and never sends these recognition-only clips to the reply
provider.

Phase 8C.3 remains open. Reliable barge-in and detection of unclear
transcripts are still required. Existing-model Nepali accuracy remains a
known limitation even with healthy levels and explicit selection. A
separate future evaluation of a Nepali-focused offline model on consented,
unseen human utterances is recommended before any model change. No
completion archive was created. Prior checkpoint hashes were verified,
and no audio was saved or uploaded.

### Focused interruption and uncertainty debugging

The [pre-debugging archive](../checkpoints/aether-phase-8c3-before-focused-debugging.zip)
contains 74 project files and the 195-test baseline. The file manifest
and archive integrity were verified against the workspace before editing.
SHA-256
`842cb313ffa5cba655bd41316c1a7f16c181f5915b1b6e7d32d46d0c063f0269`.
The updated signed-in suite passed 198 tests with zero skips.

Both missed physical interruptions had zero callback-gap resets. They
reached five of seven qualifying blocks, with 13 and 25 qualifying blocks
overall. The old gate allowed two weak blocks total per candidate. A third
weak block could reset an otherwise plausible interruption, even when the
weak blocks were separated by qualifying speech. A correlated echo block
could also reset the candidate. The aggregate diagnostics did not record
which of those reset reasons occurred in the physical trials.

The revised gate keeps seven qualifying blocks as the cancellation requirement.
It allows isolated weak blocks within at most 11 candidate blocks and 450 ms,
with at most two consecutive weak blocks. Echo matches, transport faults,
and long gaps still break the candidate. Qualifying levels and residual
thresholds are unchanged. Non-echo pre-roll and weak blocks remain available
to transcription. Diagnostic counters distinguish echo, weak, window, and
callback-gap resets.

Paired 48 kHz synthetic PCM trials used 16 different voice-like and echo
signals per scenario. Times are measured from the simulated onset.

| Scenario | Previous gate | Bounded gate |
| --- | ---: | ---: |
| Continuous speech | 16/16 at 210 ms median | 16/16 at 210 ms median |
| Speech with separated weak blocks | 0/16 | 16/16 at 300 ms median |
| Speech with correlated echo in the gaps | 0/16 | 0/16 |
| Echo only | 0/16 | 0/16 |
| Steady fan proxy plus echo | 0/16 | 0/16 |
| Isolated clicks | 0/16 | 0/16 |

There were zero false interruptions across 48 negative controls per gate.
Echo-dominated gaps are a remaining failure mode. The synthetic study does
not establish the cause of the physical misses or the room false-alarm rate.

The unclear physical sample began with 32% Auto language confidence.
A forced retry could replace the original language score with model
metadata that reports certainty by construction. The earlier checks also
used speech-window coverage, which shows that sound was present in each
window and does not establish that the words were right. Original
segment scores and retry text were not retained for replay.

The new decision retains the original Auto confidence, checks accepted
segment scores, and looks for poor agreement when a low-confidence retry
produces a different transcript in an overlapping script. A single-script
result below 40% Auto confidence is held even after a forced retry.
Usable uncertain text can be manually approved with `/transcript confirm`.
The default `/transcript repeat` asks for a repeat without routing the text.
Incomplete or empty transcripts are withheld in either mode. Strong mixed
evidence can still be accepted. These heuristics can reject valid speech
and cannot catch confident recognition errors.

A simulated 32% Auto estimate followed by an apparently certain retry
was withheld by default. In review mode, declining withheld it and approval
returned the original wording without editing the grammar. A new synthetic
English learner phrase stayed at 0% character error before and after.
Nepali recognition tuning is deferred to a separate evaluation. Nepali voice
output and typed conversation are unchanged. Physical validation of these
changes remains pending fresh permission.

### Focused physical retest

The signed-in Windows suite passed all 198 automated tests in 12.08 s
with zero skips. Separate simulated `/talk` dispatch checks verified that
four held or declined candidates (command and chat wording in both repeat
and review modes) caused zero command executions and zero provider calls.

The echo-only control played for 7.98 s with zero false interruptions and
no endpoint in the next four seconds. Listening reopened 561 ms after
playback. It screened 260 blocks and recorded 22 echo or startup-guard
blocks, two qualifying blocks, a longest run of two, one echo reset,
and zero weak, window, or callback-gap resets.

| Interruption request | Qualified / longest of 7 | Echo / weak / window / callback-gap resets | Reopened | Follow-up character error |
| --- | ---: | ---: | ---: | ---: |
| Can you add twelve and nineteen for me? | 9 / 4 | 0 / 3 / 0 / 0 | 545 ms | 56% |
| Please tell me what seven times nine is. | 11 / 5 | 3 / 0 / 0 / 0 | 553 ms | 47% |
| How much is fifty minus seventeen? | 14 / 5 | 2 / 5 / 0 / 0 | 557 ms | 44% |
| Could you divide eighty-four by seven? | 1 / 1 | 1 / 0 / 0 / 0 | 541 ms | 44% |
| What do I get if I add twenty-six and eighteen? | 17 / 5 | 4 / 4 / 0 / 0 | 552 ms | 42% |

Playback and active generation cancellation succeeded in zero of five
attempts. The initial streams finished normally. None retained an
interrupted request, so cancellation latency, request character error,
opening preservation, and interruption answer accuracy were unmeasurable.
The earlier 347 ms success was not reproduced. Fresh listening reopened
in all five trials after normal playback, with a median of 552 ms.
Whole-system CPU averaged 15–20% across the individual trial intervals,
with sampled total RAM peaking at 12.11 GiB. Echo and weak-block resets
occurred, while neither window expiry nor callback gaps were observed.

The earlier `review-repeat` trial returned an English transcript at 70%
Auto language confidence with 6% character error. Endpoint latency was
1,350 ms, Auto decode took 8.57 s wall time, and peak working set was
750 MiB. This attempt did not exercise the repeat path. No decline,
approval, or grammar result was recorded. The harness was closed before
the classroom review.

### Silent follow-up

All 198 regression tests passed in the signed-in Windows session with zero
skips. A mocked review confirmed that cancellation while the confirmation
prompt is open withholds the candidate even if the response is Yes.

An in-memory 48 kHz sweep used 16 seeded broadband playback references.
The input heard a delayed, scaled copy before a sinusoidal residual was
added. Echo alone produced 0/16 triggers. A residual at 1× or 2× echo RMS
also produced 0/16 at each level. At 3× and 4× the gate triggered 16/16
at each level. This is consistent with the gate's floor of 2.6 times its
learned echo level. A 100 ms playback reference also produced no trigger
when fed synthetic speech-like input through 360 ms, after the 200 ms
startup guard had elapsed. Neither case establishes physical microphone
sensitivity.

Across 1,825 blocks, screening took 0.33 ms median and 0.54 ms at the 95th
percentile against a 30 ms block interval. That timing covers the gate in
isolation. Decode remains the larger measured delay in the earlier physical
trial. The fallback can add a second decode at beam size 3.

### Resume physical checks when audio is permitted

Run the existing harness with `focused --from review-repeat` to retry the
inconclusive repeat trial and continue through decline, approval, and
grammar. Keep PCM in memory and record outcome metrics without retaining
the spoken text.

- Repeat passes when unclear speech is withheld and the repeat path is
  observed. A returned transcript leaves that path unverified.
- Decline and approval each require a confirmation prompt. Decline must
  leave the candidate ineligible for routing. Approval must return the
  candidate wording and make it eligible in the harness.
- Grammar passes when the Auto transcript retains both deliberately
  nonstandard forms. Record the explicit-language result separately.
- Keep the echo control and five interruption attempts as the baseline.
  If running a targeted interruption follow-up, compare the same phrase and
  setup at normal and reduced speaker volume. Record cancellation, gate
  resets, opening retention, answer accuracy, and listening recovery.

### November 27 physical follow-up

The `resume-physical` sequence uses three new spoken requests followed by
repeat, decline, approval, and grammar checks. The prior echo control
remains the baseline. The signed-in Windows regression run passed all
198 tests with zero skips in 17.64 s.

| Trial | Interruption and answer | Automatic recovery | Gate evidence |
| --- | --- | --- | --- |
| Movie duration | Missed. The initial generation finished normally. | 646 ms. The follow-up matched the reference. | 7 qualifying blocks, longest run 2 of 7, 2 echo resets, 1 weak reset, zero window or callback-gap resets. |
| Pizza slices | Missed. The initial generation finished normally. | 680 ms. Follow-up character error 14%. | 13 qualifying blocks, longest run 6 of 7, 1 echo reset, 3 weak resets, zero window or callback-gap resets. |
| Driving arrival time | Missed. The initial generation finished normally. | 625 ms. The follow-up matched the reference. | 10 qualifying blocks, longest run 5 of 7, 3 echo resets, zero weak, window, or callback-gap resets. |

No interrupted requests were captured or answered. Automatic listening
reopened after all three ordinary replies.

| Trial | Observed outcome |
| --- | --- |
| Default repeat | Auto returned an exact English transcript at 78% language confidence. The repeat path was unverified in default mode. |
| Review decline | Auto selected unsupported Hindi at 72% language confidence. The transcript was withheld and the repeat prompt appeared. No confirmation was offered, so decline remains unverified. |
| Review approval | Auto returned an exact English transcript at 78% language confidence. The transcript was eligible without confirmation, so manual approval remains unverified. |
| Deliberate grammar | Both target forms survived in Auto and explicit English. The full sentence had 12% character error in both decodes. |

Phase 8C.3 remains open. Reliable interruption, capture and answering of
the interrupted request, and natural activation of manual transcript
confirmation are still unverified. No verified completion checkpoint was
created.

The pending natural approval retry returned an exact English transcript
at 67% language confidence without offering review. A separate in-memory
test used live microphone input and overrode only the Auto language
confidence metadata to 39% for recognized English. The confirmation dialog
appeared, and Yes returned the exact transcript as eligible for routing.
The first decline attempt produced a repeat prompt without a reviewable
candidate. A second decline attempt displayed the dialog but recorded an
approval. The physical No branch remains unverified. This controlled
result verifies manual approval in the harness. It does not establish how
often real uncertain speech offers review.

### Phase 8C.3A manual interruption

The pre-implementation checkpoint
`checkpoints/aether-phase-8c3a-before-manual-interruption.zip` contains 75
verified project files. Its manifest also verifies the 13 earlier
checkpoints and the Phase 8C.4 plan.

In the dashboard, Stop Speaking cancels the current local reply and
returns to listening. The shortcut defaults to F8 and can be changed or
disabled in Settings for the current app run. Speak Now appears on the
first fresh microphone block. Experimental acoustic interruption is off
at startup and can be enabled in Settings. The existing echo gate was
left unchanged.

All 204 automated tests passed with zero skips, comprising the 198
existing regressions and six new tests. Verification used synthetic or
mocked inputs. Audible stop timing and physical recovery remain pending
permission for a microphone and speaker trial.

A WinRT audio-effects metadata query on Windows 11 build 26200 reported
AcousticEchoCancellation for the default and communications capture
roles in both Speech and Communications modes. No audio streams were
opened. The result establishes that Windows lists the effect for those
profiles. The effect on AETHER's current stream and performance with
overlapping speech remain to be measured.

#### Phase 8C.3A physical results

The [30 recorded outcomes](phase-8c3a-physical-results.json) contain timing
and outcome fields only. All 30 interruptions were recorded as button
clicks. The first 15 met the planned button allocation and all 15 stopped
playback. The 15 planned F8 trials did not establish physical shortcut
operation. Active local generation closed with cancellation in all 14
trials where it was still running. No interrupted turn played another
sentence. All 30 returned to listening.

The final follow-up matched exactly in 27/30 trials and the expected
answer appeared in 29/30 replies. Six trials needed a second captured
utterance. Button-to-purge median and p95 were 119.1 and 239.7 ms.
Button-to-first-block median and p95 were 884.7 and 1,009.4 ms across 29
consistent timing records. Trial 17 has inconsistent first-block and
display timestamps and is excluded only from the paired recovery timing.
The 750 ms recovery target was missed. The 150 ms audible-stop target
remains unverified because the recorded purge is a software measurement.
Phase 8C.3A remains partially validated, with F8, recovery latency, and
transcript reliability outstanding.

### Phase 8C.3B software investigation

The [pre-prototype checkpoint](../checkpoints/aether-phase-8c3b-before-duplex-prototype.zip)
contains 78 verified files. Its manifest records the 14 previous
checkpoint digests, the Phase 8C.4 plan digest, and the physical results.
Archive SHA-256 is
`b7589b724afccf56d7739e645f69bdfac5e197fe72fd9f8cce02be90fd7c4590`.

WinRT reported AEC On for the default microphone in Communications,
Speech, and Other categories with Default processing. The equivalent
Raw profiles listed no active effects. Default and Communications roles
resolved to the same input and output endpoints. The available WASAPI
pair was the AMD microphone array and Realtek speakers. WinRT returned no
configurable AEC reference object for the queried profiles. This reports
what the endpoint advertises. It does not establish which effect the
current PortAudio stream receives or whether its acoustics meet the
interruption targets. The query opened no audio stream.

The isolated [duplex prototype](../voice/duplex_prototype.py) supplies
10 ms input and actual render blocks with separate ADC and DAC timestamps,
bounded queues, and reference alignment. It resets the VAD and pre-roll
after reference loss. The installed Silero model consumes cleaned frames
and a 300 ms buffer retains the opening for handoff. The dashboard does
not start the prototype. Manual Stop Speaking remains available and
automatic interruption stays disabled by default.

The benchmark uses an intentionally simple calibrated single-tap echo
path as a test fixture. In echo-only input, VAD triggered with uncleaned
audio and stayed silent with perfectly aligned cancellation. A 2 ms
reference error or a simulated reflection caused false triggers with the
single-tap fixture. This rules out that filter as a production fallback.
No physical audio was used. Physically verifying the native effect,
render pairing, device clock behavior, and double-talk capture requires
separate consent.

With local Ollama generating for 11.47 s during a 12 s paced run, the
synthetic callback-to-VAD path took 0.489 ms median and 1.493 ms p95 per
10 ms frame. VAD fired 160 ms after the injected request started. The
retained prefix started 140 ms before the request, and offline Whisper
returned the opening and full synthetic request at 0% character error.
The benchmark process used 0.922 CPU seconds, its working set grew by
30.9 MiB before Whisper, and the sampled system reached 11.86 GiB RAM
with 53.0% mean CPU. These figures exclude physical audio I/O latency.
All 209 signed-in Windows tests passed with zero skips, including the
205 existing tests and four prototype regressions.

With microphone permission, collect a fixed local-only set of English, Nepali,
and Japanese utterances, including multiple speakers where practical. Report
language-label accuracy, English word error rate, Japanese and Nepali character
error rates, and whether each switched clause survives. Record endpoint
latency and false starts, clipped pauses, genuine interruptions, and recovery
for quiet, fan noise, and background speech. Report decode latency and peak RAM
alongside accuracy on the laptop. Keep Teacher Mode on the roadmap until these
checks have been completed.
