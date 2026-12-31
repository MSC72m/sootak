# Investigation Notes

## 2026-04-15/17 - Upload Flow Decisions and Final Direction

- Root issue observed in earlier iterations: synchronous upload behavior on request path caused poor UX on larger media.
- Final direction: direct-to-S3 multipart only for ingestion data plane.
- `POST /v1/uploads/*` is the upload control plane.
- `POST /v1/transcriptions` is canonical for starting transcription and now requires a completed `upload_id`.
- This allows test/client reuse of already-uploaded files (no forced re-upload for each test run).

## Current Rules

- Upload session lifecycle:
  - `initiated` -> `uploading` -> `uploaded`
  - terminal: `failed|aborted|expired`
- Upload completion no longer auto-creates transcription work.
- Transcription creation/publish happens when client submits completed `upload_id` to `POST /v1/transcriptions`.
- Idempotent upload-initiate races are handled by returning existing upload session and aborting duplicate multipart upload state.
