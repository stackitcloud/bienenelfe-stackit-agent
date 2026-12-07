# Speech, music and video soundtracks

The STACKIT Assistant can generate spoken recordings and music, and include them in a video from a single natural-language request. The direct Bienenelfe profile has no media tools. All inference runs on the project's media worker; no external inference API is used.

## Chat usage

- **Speech:** `Create a German audio recording saying exactly: "Willkommen bei unserem gemeinsamen Test."`
- **Music:** `Generate 30 seconds of quiet instrumental piano music, without singing.`
- **Song:** `Generate a twenty-second German pop song with these lyrics: "Heute scheint die Sonne, wir gehen hinaus."`
- **Finished video:** `Create a ten-second film of a sailboat on calm water, with quiet piano music and a German narrator saying: "Ein ruhiger Morgen auf dem Wasser."`
- **Photo animation:** Upload a photo and ask for a short animation with the desired music and narration in the same message.
- **Follow-up:** After a video result, ask `Add gentle guitar music to this video. Keep the pictures unchanged.` The backend copies that signed video locally and replaces its soundtrack without regenerating the pictures. This replaces the soundtrack as a whole; specify both narration and music when both should be in the new result.

The assistant selects and prepares the components. Users do not need to name models, invoke tools, or request the intermediate steps. Videos remain silent unless sound is requested. Speech and music appear in an audio player with a WAV download; combined videos appear in the video player with an MP4 download. Progress describes loading, generation and final assembly. The signed result page also supports audio playback.

Narration is voice-over, not lip-synchronized speech by people in the video. Audio uploads, voice cloning, external video URLs and environmental sound generation are not implemented. Soundtrack editing currently accepts only a video previously generated in the same supplied chat history. Unrelated requests do not inherit that video.

## Models and limits

| Function | Dedicated worker | Application limit |
|---|---|---|
| Speech | Qwen3-TTS 12Hz 1.7B CustomVoice | 1,500 text characters; at most 120 seconds of generated speech |
| Music and singing | ACE-Step 1.5 XL SFT, 4B DiT, 32 steps | 1–120 seconds of exported audio; default 30 |
| Video with soundtrack | Existing Wan pipeline, followed by Qwen3-TTS and/or ACE-Step | 10 seconds per clip; composed films up to 60 seconds |

Speech follows the supplied text and language; its natural duration is reported, not forced to the nominal video/music duration. Supported speech languages include German and English. Built-in voices include Ryan and Aiden (male), Vivian and Serena (female); pronunciation and delivery still require listening checks. Music lyrics are separate from spoken narration; empty lyrics request instrumental music.

ACE-Step generates at least ten seconds internally. Shorter requested music beds are trimmed and faded to the final duration; they are not looped or stretched. Longer music is generated to the requested duration. For videos, the measured video duration controls the soundtrack. Short speech is padded with silence. Speech that only slightly exceeds the available time may be accelerated by at most 15%; longer speech fails with an explicit request for shorter narration. Spoken words are never deliberately cut to fit. Newly composed narration is kept brief by the planning prompt. Mixing reduces music volume under speech, applies fades and a limiter, and copies the original video stream without re-encoding it.

The music model runs directly from the prepared musical description and lyrics without ACE-Step's auxiliary planning LM. Bienenelfe prepares those inputs. The official ACE-Step base bundle includes the unused auxiliary model and default DiT because its loader validates that bundle; neither is loaded for this integration.

The [Qwen3-TTS model](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice) is published under Apache-2.0; the [ACE-Step XL SFT model](https://huggingface.co/ACE-Step/acestep-v15-xl-sft) is published under MIT. This integration does not include MMAudio. Model weights, ACE-Step source and the source archive checksum are pinned. The ACE-Step loader executes model implementation code from the pinned local installation; it cannot select arbitrary model repositories from chat input.

## Execution and configuration

One persistent media job represents the complete requested result. Its supervisor starts one model subprocess at a time: visual generation, speech, music, then CPU assembly with FFmpeg. Each model process exits and releases its GPU memory before the next stage begins. Existing videos skip visual generation. A cancellation or job deadline terminates the entire process group, including child processes. A failed component fails the complete job instead of silently publishing an unvoiced video. The existing queue, job deadline, authentication, signed links and retention policy apply; see [media operations](media.md).

The audio dependencies use `/opt/audio`, a separate Python environment inside the media image. They use PyTorch 2.10 and Transformers 4.57; the established visual runtime retains its existing libraries. This increases the image size but avoids changing the working video implementation. There is no additional network listener or externally accessible audio service.

Configuration and implementation:

- `assistant/plugins/speech-generation/plugin.yaml` and `music-generation/plugin.yaml`: capability discovery and activation.
- `assistant/prompts/planner.md` and `media-prepare.md`: choosing components, preserving spoken words, preparing music and composing narration.
- `services/media/models.quality.yaml`: immutable model revisions, generation settings and mix gains.
- `services/media/pipeline.py`: ordered execution and final artifact publication.
- `services/media/audio_worker.py`: the Qwen3-TTS and ACE-Step adapters.
- `services/media/audio_mix.py`: duration checks, fades, mixing and muxing.
- `services/media/requirements-audio.txt` and `Dockerfile`: isolated audio environment and pinned ACE-Step source.

Only the dedicated quality profile enables audio. The shared-host profile rejects unavailable audio capabilities. Install or update using `scripts/configure-media-host.sh`; apply assistant configuration using `scripts/assistant-config.sh apply`. The media Compose file remains `/opt/kolibri/deploy/media/compose.yaml` on the media server. No new credentials are required.

## API and verification

Use the existing authenticated [chat API](api.md) with model ID `STACKIT-Assistent`, natural-language messages and streaming enabled. Audio responses contain an `<audio>` block and download link; videos contain a `<video>` block. Long jobs can return the signed, automatically refreshing result page. No separate public audio-generation endpoint is exposed.

Unit tests cover capability selection, reference redaction, signed WAV/range access, input validation, and local signed-video reuse. `tests/integration/test_audio_routing_live.py` exercises the real planner and preparation without starting GPU jobs. GPU acceptance must additionally check speech intelligibility and wording, music generation, complete video soundtracks, unchanged video frames for follow-ups, cancellation, and playback in the actual chat UI. Keep generated test artifacts and signed URLs outside Git.


## Deployment acceptance (2026-12-01)

Measured on the dedicated single-L40S worker, with the pinned revisions above:

| Probe | Result |
|---|---|
| German Qwen3-TTS sentence | 8 seconds of speech; 38 seconds including first load; approximately 4.1 GiB peak PyTorch GPU allocation |
| ACE-Step instrumental, 30 seconds | Successful; 124 seconds including first load; approximately 12.1 GiB peak PyTorch GPU allocation |
| ACE-Step instrumental, 120 seconds | Exactly 120 seconds exported; 50 seconds including model loading with the filesystem cache warm; approximately 12.2 GiB peak PyTorch GPU allocation |
| Native chat audio players | Speech and 12-second music both loaded and played; progress and downloads present |
| Single-prompt video with narration and music | Three-second MP4 with H.264 video and AAC audio played in the actual chat; 595 seconds end to end including cold model loads |
| Soundtrack follow-up | Replacement music played; encoded video bitstream was identical to the original |
| Music with supplied German lyrics | Twenty-second audio generated successfully; lyrical accuracy was not independently verified |
| Cancellation | Cancelling an owned job during music model loading terminated its supervisor and child; status remained cancelled |
| CPU assembly | Exact audio/video duration, unchanged encoded video stream, and explicit rejection of overlong narration passed |
| Real chat planning | Speech, instrumental music, lyrics, combined video and existing-video soundtrack requests selected the required final capabilities |

Times are observations, not latency guarantees; queueing and cold caches add time. GPU figures report PyTorch allocation rather than total device usage. A separate local speech-recognition probe recovered the German test sentence nearly verbatim. This is a wording check, not a listening assessment or a guarantee of pronunciation, musical quality or lyrical accuracy. Operator listening remains necessary for publication-quality output.

The composite UI probe validates duration, audio components, playback and follow-up reuse. It does not certify visual composition: the test requested landscape, but the planner selected a square video. Creative and format adherence still need review; this audio integration does not eliminate existing planner mistakes.

For a longer film with one continuous soundtrack, use the [video-composition extension](video-composition.md). Its scene planning and editing happen automatically before audio generation.
