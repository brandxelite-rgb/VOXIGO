# Media planning and creative skills

These five deterministic tools turn **provided text** into reviewable production
materials. They make no provider requests and never render, edit, upload, publish,
or send a media file. Exported caption text and plans still need human review.
The optional model enhancement is independent from these functions.

All calls take a JSON object; the main field is `input`. Time ranges use
seconds (numbers) or `mm:ss.mmm` / `hh:mm:ss.mmm` strings. Platform presets are
`vertical_short`, `landscape`, and `square`; the 60-second targets are editorial
recommendations, not assertions about any social platform's current limits.

## Media timeline (`media_timeline`)

Paste one **source** range per line:

```text
00:00.000 --> 00:03.000 | Opening product view
00:03.000 --> 00:05.000 | cut: Long pause
00:05.000 --> 00:08.500 | broll: Product detail
```

Optional fields:

- `scenes`: use structured entries `{start,end,label,action}` instead of
  `input`. Actions are `keep`, `cut`, `broll`, and `hold`. B-roll and hold
  annotate a piece of the source and retain its time; they do not substitute assets
  or alter playback speed.
- `source_duration`: check ranges against the total duration. If omitted, the
  end of the last scene supplies it. Gaps outside scenes and explicit cuts are
  removed from the proposed output.
- `cues`: separate timed source captions as `{start,end,text}`; alternatively
  enter timed `transcript` lines using the same syntax. Captions are clipped
  and re-timed to output offsets across retained scenes.
- `format`: provide source properties, for example
  `{"container":"mp4","video_codec":"h264","width":1920,"height":1080,"fps":30}`.
  The tool checks ratio, resolution, frame rate, suggested container/codec,
  duration target and potential cut points between frames. It does not probe a
  video file or certify delivery compliance.

The result includes source-to-output offsets, removed and retained durations,
format warnings and, when supplied, caption timings and SRT.

## Captions (`captions`)

Use a timed `input` list, a structured `cues` list, or plain script with
`duration` to create **estimated** timings. The caption report lists suggested
line breaks, reading speed, dwell-time warnings and a UTF-8 SRT string. It
does not transcribe audio, measure alignment, or use locale-specific typography.
Check captions against speech, contrast and real device layouts.

## Storyboard (`storyboard`)

Enter one beat per line. Optionally add `context`, `platform` and `duration`
(default 30 seconds). Receive a shot list with approximate time allocations,
framing direction, visual priorities and review notes. The tool does not generate
images, validate filming permits or license assets.

## Creative variants (`creative_variants`)

Give a short subject in `input` and optionally specify `audience`, `goal`,
`tone`, `cta` and `context`. The tool produces outcome-led, demonstration-led,
and question-led directions with a headline, visual approach, proof needs, and
a suggested metric for each. The directions do not invent outcomes or testimonials.

## Concept check (`concept_check`)

Paste copy in `input` and optionally specify `cta` and `platform`. The report
checks whether that CTA occurs, estimates speech time, flags long lines and
selected terms that can require substantiation, and reminds you to review asset
rights. A clean report is not fact-checking, legal advice, or a guarantee of ad acceptance.
