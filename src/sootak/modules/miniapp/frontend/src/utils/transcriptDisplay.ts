/** Transcript display types and formatters shared by MiniApp views. */

export interface DisplayTranscript {
  id: string;
  title: string;
  created_at: string;
  duration_sec: number;
  status: 'completed' | 'processing' | 'failed';
  /** Raw backend status (queued/uploading/partial/...), when available. */
  raw_status?: string;
  transcript_text: string;
  type: 'voice' | 'lecture' | 'meeting';
  source_channel?: string;
  ai_outputs: {
    short_summary: string;
    detailed_summary: string;
    tasks: string[];
    english_translation: string;
    chapters: Array<{ title: string; content: string; timestamp_sec: number }>;
  };
}


function mapStatus(s: string): 'completed' | 'processing' | 'failed' {
  if (s === 'completed' || s === 'partial_available') return 'completed';
  if (s === 'failed' || s === 'canceled') return 'failed';
  return 'processing';
}

function mapAiOutputs(apiOutputs: Record<string, { status?: string | null; text?: string | null; payload?: Record<string, unknown> | null } | null> | null): DisplayTranscript['ai_outputs'] {
  const empty = { short_summary: '', detailed_summary: '', tasks: [], english_translation: '', chapters: [] };
  if (!apiOutputs) return empty;

  const summary = apiOutputs.summary;
  const tasks = apiOutputs.tasks;
  const translation = apiOutputs.translation;
  const chapters = apiOutputs.chapters;

  return {
    short_summary: summary?.text || '',
    detailed_summary: '',
    tasks: tasks?.payload?.tasks ? (tasks.payload.tasks as Array<{ title: string }>).map(t => t.title) : tasks?.text ? [tasks.text] : [],
    english_translation: translation?.text || '',
    chapters: chapters?.payload?.chapters ? (chapters.payload.chapters as Array<{ title: string; content: string; timestamp_sec: number }>) : [],
  };
}


export const getStatusLabel = (status: string): string => {
  const labels: Record<string, string> = {
    completed: 'تکمیل شده',
    processing: 'در حال پردازش',
    failed: 'ناموفق',
    queued: 'در صف انتظار',
    uploading: 'در حال آپلود',
    partial: 'ناقص',
    partial_available: 'ناقص',
    canceled: 'لغو شده',
    cancelled: 'لغو شده',
  };
  return labels[status] || status;
};

/** Statuses after which no further progress is expected. */
export const TERMINAL_STATUSES = ['completed', 'failed', 'canceled', 'cancelled'];

export const NON_TERMINAL_STATUSES = ['queued', 'processing', 'uploading', 'partial'];

export function isNonTerminalStatus(status: string | undefined | null): boolean {
  if (!status) return false;
  return NON_TERMINAL_STATUSES.includes(status);
}

export const getStatusColor = (status: string): string => {
  const colors: Record<string, string> = {
    completed: '#2e7d32',
    processing: '#f57c00',
    failed: '#c62828',
  };
  return colors[status] || '#666';
};

export const getStatusBgColor = (status: string): string => {
  const colors: Record<string, string> = {
    completed: '#e8f5e9',
    processing: '#fff3e0',
    failed: '#ffebee',
  };
  return colors[status] || '#f5f5f5';
};

export const getTypeLabel = (type: string): string => {
  const labels: Record<string, string> = {
    voice: '🎙️ یادداشت صوتی',
    lecture: '📚 درس',
    meeting: '🤝 جلسه',
    bale: '🤖 Bale',
    telegram: '✈️ Telegram',
    web: '🌐 وب',
    rubika: '📱 Rubika',
  };
  return labels[type] || type;
};

export const formatDuration = (seconds: number): string => {
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  if (mins >= 60) {
    const hours = Math.floor(mins / 60);
    const remainingMins = mins % 60;
    return `${hours}:${remainingMins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
  }
  return `${mins}:${secs.toString().padStart(2, '0')}`;
};


export function apiTranscriptToDisplay(api: import('../services/apiClient').TranscriptionItemResponse): DisplayTranscript {
  const detailApi = api as import('../services/apiClient').TranscriptionDetailResponse;
  return {
    id: api.id,
    title: api.title || '(بدون عنوان)',
    created_at: api.created_at,
    duration_sec: api.duration_sec || 0,
    status: mapStatus(api.status),
    raw_status: api.status,
    transcript_text: detailApi.transcript_text || '',
    type: 'voice',
    source_channel: api.source_channel,
    ai_outputs: mapAiOutputs(detailApi.ai_outputs || null),
  };
}

