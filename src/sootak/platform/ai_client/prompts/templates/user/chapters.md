Divide the following transcript into coherent, topic-based chapters.

Return only valid JSON.

For each chapter, provide:
- `title`: a short, descriptive chapter title
- `content`: a concise summary of what is discussed in this chapter
- `timestamp_sec`: the chapter's start time in seconds as an integer, only if clearly indicated; otherwise omit it

Transcript:
{transcript}

Return the chapters as a JSON object with a `chapters` array.
If the transcript is too short to segment, return a single chapter covering the whole content.
Do not include markdown fences or any text before/after the JSON.
