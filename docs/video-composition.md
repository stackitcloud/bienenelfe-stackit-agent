# Longer films from chat

The active `video-composition` extension creates one edited film from several short model-generated clips. Users describe the final result; the assistant plans the scenes, allocates their durations, generates the clips, edits them and adds any requested soundtrack. No manual sequence of tool calls is required.

## Natural-language requests

- `Create a 30-second film about a peaceful day by the sea, with quiet piano music. Decide how to structure it.`
- Upload a reference image: `Create a twelve-second film from this picture with gentle movement and soft transitions. Keep the subjects' appearance consistent.`
- Optional controls: `Use three scenes: morning light, a sailboat, then sunset. Make the film vertical, twelve seconds in total, with soft fades and no audio.`
- Optional continuation: `Create a twelve-second film of a flowing stream. Continue the same shot throughout, without scene changes.`

The result is a single MP4 with playback and download in the chat. The progress messages report the current scene/part and real model steps. Scene descriptions and rendering instructions remain internal. Requests that only ask for a storyboard or advice do not start generation. The direct `Bienenelfe-1.1` profile remains a text-only model without these tools.

Individual scene timecodes, uploaded video editing and a manual timeline editor are not exposed in this version. Optional control is through total duration, scene descriptions/count, aspect, transition style, continuity and soundtrack requests.

## Limits and behavior

- Total duration: up to **60 seconds**. A short single-clip request still uses the existing video-generation extension.
- Composition: **2–8 clips**, each generated within the selected video model's ten-second limit. The assistant selects the minimum necessary count unless the user requests a feasible count. One continuous shot can require several internal clips.
- Cuts are the default. Requested fades overlap adjacent clips by 0.5 seconds. The planner accounts for this overlap, so the finished film still has the requested duration. Models generate whole seconds; only surplus frames are trimmed during editing.
- With a supplied image, separate scenes reuse that original image. Continuation mode uses the preceding clip's last retained frame as the next input. Text-only continuation can switch from text-to-video to image-to-video; editing normalizes dimensions and frame rate.
- Speech and music are generated **once for the complete film**, after editing, and mixed over its measured duration. No sound is added unless requested. Soundtrack-only follow-ups can reuse an existing composed film without regenerating its images.
- Unsupported durations or infeasible explicit scene counts are rejected rather than silently shortened. A failed scene fails the whole job; a partial film is not published as a success.

Faces, subject identity, motion and lighting can drift between clips. Reusing an image or a final frame helps conditioning but does not guarantee seamless continuity. A dissolve blends images; it does not repair conflicting content. Review the finished film before publishing it. Longer films require more GPU time, and this extension does not accelerate the underlying models.

## Plugin configuration

`assistant/plugins/video-composition/plugin.yaml` owns activation, discovery, limits and its planning-prompt reference. `planning.md` controls scene planning in English. The plugin requires `video-generation`; it can be disabled independently while ordinary short videos remain available. The STACKIT Assistant includes active plugins automatically. Apply changes with `scripts/assistant-config.sh apply`.

The shared media-preparation prompt handles duration, aspect, optional scene count, transitions, continuity and soundtrack choices. Scene planning normally uses one additional bounded language-model call, with at most one automatic retry for an invalid structured plan. Each scene description is bounded to 400 characters in the output schema. Python validates the controls and computes frame counts; it contains no topic-specific story templates. A sequence remains one queued media job and one result artifact.

Worker limits are in `services/media/models.quality.yaml` under `video_sequence`; keep them aligned with the plugin options. The dedicated quality worker enables composition; the shared-host profile rejects it. No extra model weights or credentials are required.

`services/media/video_sequence.py` runs scene workers sequentially, relays progress, optionally extracts a reference frame and edits with FFmpeg. `pipeline.py` then adds the full soundtrack. The existing Compose file on the media server remains `/opt/kolibri/deploy/media/compose.yaml`.

Each scene process exits before the next loads, releasing its GPU memory. Cancellation terminates the supervisor and child process group. Composition jobs have a two-hour worker deadline. The chat waits for up to its configured media deadline (currently twenty minutes); longer jobs return a signed result-page link that refreshes until playback is ready. This does not require the user to request the remaining generation steps. Signed links, authentication, queue bounds and retention are shared with other [media jobs](media.md).

Private intermediate clips, scene requests and worker logs are stored under the job directory (`scene-01/`, `scene-02/`, etc.) and removed by the existing retention cleanup. They are not exposed through the public artifact endpoint. Final metadata records model revisions, scene counts, timing and transition mode. Keep test artifacts and signed URLs out of Git.

## Verification

- Unit tests cover exact frame budgets, fade overlap, disabled capabilities, automatic planning and rejection of unsupported or incomplete plans.
- `tests/integration/test_video_editing.py` checks real CPU FFmpeg output: cuts, visible fades, mixed input frame rates and exact total duration.
- `tests/integration/test_video_composition_routing.py` checks the real model's automatic planning and optional user controls without starting GPU jobs.
- `tests/browser/test_media_webui.py --sequence` uses `MEDIA_TEST_IMAGE` as a synthetic/operator-owned fixture. It asks for one twelve-second film without a clip count, checks automatic two-scene planning, fades, music, landscape format, progress, duration, download and actual player playback. Results stay in the private `MEDIA_TEST_OUTPUT` directory.

A successful workflow test verifies execution, not visual quality for arbitrary subjects.

## Deployment acceptance

The dedicated L40S worker completed an authenticated chat request for a twelve-second landscape film from a synthetic sailboat image, with soft transitions and quiet instrumental music. The request contained no clip count or generation steps. The assistant selected two continuation parts and the complete job finished in 993 seconds. The output was H.264, 1280 × 704, 192 frames at 16 fps, exactly 12.0 seconds, with a non-silent stereo AAC soundtrack. Browser checks verified playback, download and progress for both parts. Sampled frames before, during and after the transition retained the boat and overall scene; this fixture does not test facial identity.

Real-model planning checks also covered automatic thirty-second planning, an explicit three-scene portrait film, a continuous shot and rejection of a sixty-one-second request. CPU FFmpeg checks covered visible fades, cuts, mixed frame rates and continuation-frame extraction. The full repository check passed 150 tests in 20 suites. The sixty-second limit is validated by frame-budget tests, not by a full sixty-second GPU render.
