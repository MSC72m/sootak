Extract actionable tasks from the following transcript.

For each task, provide:
- `title`: a short, concrete description of what needs to be done
- `owner`: the person responsible (if explicitly mentioned in the transcript)
- `due_text`: any deadline or timeframe mentioned (if present)
- `priority`: "high", "normal", or "low" (infer from context if not explicit)
- `source_context`: a short excerpt from the transcript that supports this task
- `status`: always "open"

Transcript:
{transcript}

Return the tasks as a JSON object with a `tasks` array. If there are no actionable tasks, return an empty array.