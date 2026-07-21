# Module: Audio_Chunking

## Responsibility

Owns deterministic long-audio chunk planning and export for the transcription pipeline.

This module turns a source audio file into:

- chunk boundaries,
- exported chunk files,
- chunk manifest metadata,
- analysis artifacts useful for debugging and tuning.

## Non-responsibilities

- transcription state transitions,
- ASR provider calls,
- platform-specific client behavior,
- billing or entitlements,
- AI post-processing outputs.

## Public Interfaces

- `AudioChunkingService.plan_and_export(...)`
- chunk planning/value objects used by the transcription worker layer
- manifest output consumed by downstream transcription processing

## Domain Concepts

- chunk duration constraints: min/target/max
- Silero speech interval segmentation
- explicit core/decode ownership ranges
- deterministic forced-boundary overlap planning
- chunk manifest and export artifact set

## Invariants

- chunking must remain deterministic for the same input/config
- planning must honor configured duration boundaries
- chunk ordering must match source ordering exactly
- exported chunk files and manifest must describe the same plan
- planning quality should be inspectable via analysis output

## Side Effects

- reads source audio from local temp path
- decodes audio into PCM for analysis
- exports chunk files into temp output directory
- writes manifest and analysis log files

## Failure Modes

- audio decode failure or unsupported/corrupted input
- invalid chunk config
- temp directory/file write failure
- export failure for one or more chunks
- CPU-heavy processing causing latency if called incorrectly on event loop

## Dependencies

- vendored Silero ONNX model and ONNX Runtime
- temp filesystem
- chunk config from settings and caller input

## Testing Strategy

- deterministic planner tests for chunk boundaries and cut rules
- regression tests for edge cases in silence/noise handling
- service-level tests for manifest/export output shape
- fixture-based tests for corrupted or unusual audio inputs where practical

## Operational Notes

- this module is CPU-heavy and intentionally offloads work from the async event loop
- tune via `docs/audio_chunking_spec.md` and related config rather than ad hoc code changes
- debugging often requires looking at both manifest and analysis artifacts

## Common Pitfalls

- moving chunking logic into transcription domain code
- introducing heuristic behavior that breaks determinism without explicit approval
- blocking async hot paths with sync decode/export work
- changing planning rules without updating the audio chunking spec and tests
