Extract actionable tasks from the following transcript.

Return only valid JSON.

For each task, provide:
- `title`: a short, concrete description of what needs to be done
- `owner`: the person responsible (if explicitly mentioned in the transcript)
- `due_text`: any deadline or timeframe mentioned (if present)
- `priority`: "high", "normal", or "low" only when you are confident; otherwise use "normal"
- `source_context`: a short excerpt from the transcript that supports this task
- `status`: always "open"

Transcript:
{transcript}

Return the tasks as a JSON object with a `tasks` array.
If there are no actionable tasks, return `{{ "tasks": [] }}`.
Do not include markdown fences or any text before/after the JSON.
