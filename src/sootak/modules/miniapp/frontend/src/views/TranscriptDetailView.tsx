import React, { useState, useEffect } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';
import { apiClient } from '../services/apiClient';
import { getTranscriptById } from '../data/mockData';
import { getStatusLabel, getTypeLabel, formatDuration, apiTranscriptToDisplay, isNonTerminalStatus } from '../utils/transcriptDisplay';
import type { TranscriptionDetailResponse } from '../services/apiClient';
import { formatDateTime } from '../utils/persian';
import type { DisplayTranscript } from '../utils/transcriptDisplay';

type AiTab = 'summary' | 'tasks' | 'translation' | 'chapters';

export const TranscriptDetailView: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const { isDemo } = useAuth();
  const [activeTab, setActiveTab] = useState<AiTab>('summary');
  const [transcript, setTranscript] = useState<DisplayTranscript | null>(null);
  const [loading, setLoading] = useState(true);
  const [renaming, setRenaming] = useState(false);
  const [generating, setGenerating] = useState<string | null>(null);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [detail, setDetail] = useState<TranscriptionDetailResponse | null>(null);
  const [pendingAi, setPendingAi] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const loadDetail = React.useCallback(async (silent = false) => {
    if (!id) return;
    if (!silent) setLoading(true);
    try {
      const resp = await apiClient.getTranscription(id);
      setDetail(resp);
      setTranscript(apiTranscriptToDisplay(resp));
      setError(null);
      // Resolve a pending AI request once its output is ready or failed.
      setPendingAi((prev) => {
        if (!prev) return prev;
        const out = resp.ai_outputs?.[prev];
        if (out && (out.status === 'failed' || out.status === 'completed' || out.text)) {
          if (out.status === 'failed') {
            setActionMessage(out.error_message || 'تولید خروجی هوش مصنوعی ناموفق بود.');
          } else {
            setActionMessage('خروجی هوش مصنوعی آماده است.');
          }
          return null;
        }
        return prev;
      });
    } catch (err) {
      if (isDemo) {
        // Demo-gated fallback only (VITE_DEMO_MODE=true via AuthContext).
        const mock = getTranscriptById(id);
        setTranscript(mock || null);
        setError(null);
      } else if (!silent) {
        setError(err instanceof Error ? err.message : 'خطا در بارگذاری رونویسی');
      }
    } finally {
      if (!silent) setLoading(false);
    }
  }, [id, isDemo]);

  useEffect(() => {
    void loadDetail();
  }, [loadDetail]);

  // Poll while the transcription or a requested AI output is non-terminal.
  const rawStatus = detail?.status ?? transcript?.raw_status;
  const aiPending = detail?.ai_outputs
    ? Object.values(detail.ai_outputs).some(
        (o) => o && ['queued', 'processing', 'pending', 'running'].includes(o.status || ''),
      )
    : false;
  const shouldPoll = isNonTerminalStatus(rawStatus) || aiPending || pendingAi !== null;
  useEffect(() => {
    if (!shouldPoll) return;
    const timer = setInterval(() => { void loadDetail(true); }, 3000);
    return () => clearInterval(timer);
  }, [shouldPoll, loadDetail]);

  const downloadText = (filename: string, text: string, mime = 'text/plain;charset=utf-8') => {
    const blob = new Blob([text], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  };

  const aiTextForTab = (): string => {
    if (!transcript) return '';
    const ai = transcript.ai_outputs;
    switch (activeTab) {
      case 'summary': return `${ai.short_summary}\n\n${ai.detailed_summary}`.trim();
      case 'tasks': return ai.tasks.map((t, i) => `${i + 1}. ${t}`).join('\n');
      case 'translation': return ai.english_translation;
      case 'chapters': return ai.chapters.map((ch) => `[${formatDuration(ch.timestamp_sec)}] ${ch.title}\n${ch.content}`).join('\n\n');
    }
  };

  const handleCopy = async () => {
    if (!transcript?.transcript_text) return;
    try {
      await navigator.clipboard.writeText(transcript.transcript_text);
    } catch {
      const ta = document.createElement('textarea');
      ta.value = transcript.transcript_text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
    }
    setActionMessage('متن رونویسی کپی شد.');
  };

  const handleCancel = async () => {
    if (!id) return;
    if (!window.confirm('رونویسی در حال انجام لغو شود؟')) return;
    setCancelling(true);
    try {
      await apiClient.cancelTranscription(id);
      setActionMessage('درخواست لغو رونویسی ثبت شد.');
      await loadDetail(true);
    } catch (err) {
      setActionMessage(err instanceof Error ? err.message : 'لغو رونویسی ناموفق بود.');
    } finally {
      setCancelling(false);
    }
  };

  const handleDelete = async () => {
    if (!id) return;
    if (!window.confirm('این رونویسی برای همیشه حذف شود؟ این عمل قابل بازگشت نیست.')) return;
    setDeleting(true);
    try {
      await apiClient.deleteTranscription(id);
      navigate('/history', { replace: true });
    } catch (err) {
      setActionMessage(err instanceof Error ? err.message : 'حذف رونویسی ناموفق بود.');
      setDeleting(false);
    }
  };

  const handleRename = async () => {
    if (!transcript || !id) return;
    const newTitle = prompt('عنوان جدید:', transcript.title);
    if (!newTitle || newTitle === transcript.title) return;
    setRenaming(true);
    try {
      await apiClient.updateTranscriptionTitle(id, newTitle);
      setTranscript(prev => prev ? { ...prev, title: newTitle } : null);
      setActionMessage('عنوان با موفقیت تغییر کرد.');
    } catch (err) {
      setActionMessage(err instanceof Error ? err.message : 'تغییر عنوان ناموفق بود.');
    } finally {
      setRenaming(false);
    }
  };

  const handleGenerate = async (feature: AiTab) => {
    if (!id) return;
    setGenerating(feature);
    setActionMessage(null);
    try {
      const triggers: Record<AiTab, () => Promise<unknown>> = {
        summary: () => apiClient.triggerSummary(id),
        tasks: () => apiClient.triggerTasks(id),
        translation: () => apiClient.triggerTranslation(id),
        chapters: () => apiClient.triggerChapters(id),
      };
      await triggers[feature]();
      setPendingAi(feature);
      setActionMessage(`درخواست ${feature === 'summary' ? 'خلاصه' : feature === 'tasks' ? 'وظایف' : feature === 'translation' ? 'ترجمه' : 'فصل‌بندی'} ثبت شد. در حال آماده‌سازی خروجی...`);
      void loadDetail(true);
    } catch (err) {
      setActionMessage(err instanceof Error ? err.message : 'خطا در ثبت درخواست.');
    } finally {
      setGenerating(null);
    }
  };

  if (loading) {
    return (
      <div style={styles.container}>
        <div style={styles.loadingState}>در حال بارگذاری...</div>
      </div>
    );
  }

  if (error && !transcript) {
    return (
      <div style={styles.container}>
        <div style={styles.emptyState}>
          <p style={styles.emptyIcon}>⚠️</p>
          <p style={styles.emptyText}>{error}</p>
          <button onClick={() => void loadDetail()} style={styles.backButton}>
            تلاش مجدد
          </button>{' '}
          <button onClick={() => navigate('/history')} style={styles.backButton}>
            بازگشت به تاریخچه
          </button>
        </div>
      </div>
    );
  }

  if (!transcript) {
    return (
      <div style={styles.container}>
        <div style={styles.emptyState}>
          <p style={styles.emptyIcon}>📄</p>
          <p style={styles.emptyText}>رونویسی مورد نظر یافت نشد</p>
          <button onClick={() => navigate('/history')} style={styles.backButton}>
            بازگشت به تاریخچه
          </button>
        </div>
      </div>
    );
  }

  const hasAiOutputs = transcript.status === 'completed' && transcript.ai_outputs?.short_summary;

  const tabs: { key: AiTab; label: string }[] = [
    { key: 'summary', label: 'خلاصه' },
    { key: 'tasks', label: 'وظایف' },
    { key: 'translation', label: 'ترجمه' },
    { key: 'chapters', label: 'فصل‌ها' },
  ];

  const renderAiTab = () => {
    if (!hasAiOutputs) {
      return (
        <div style={styles.emptySection}>
          <p>خروجی هوش مصنوعی در دسترس نیست.</p>
          {transcript.status === 'processing' && (
            <p style={styles.hint}>این رونویسی هنوز در حال پردازش است.</p>
          )}
        </div>
      );
    }

    const ai = transcript.ai_outputs;

    switch (activeTab) {
      case 'summary':
        return (
          <div>
            <div style={styles.aiCard}>
              <h4 style={styles.aiCardTitle}>خلاصه کوتاه</h4>
              <p style={styles.aiText}>{ai.short_summary}</p>
            </div>
            <div style={styles.aiCard}>
              <h4 style={styles.aiCardTitle}>خلاصه مفصل</h4>
              <p style={styles.aiText}>{ai.detailed_summary}</p>
            </div>
          </div>
        );
      case 'tasks':
        return (
          <div style={styles.taskList}>
            {ai.tasks.map((task, i) => (
              <div key={i} style={styles.taskItem}>
                <span style={styles.taskBullet}>{i + 1}.</span>
                <span style={styles.taskText}>{task}</span>
              </div>
            ))}
          </div>
        );
      case 'translation':
        return (
          <div style={styles.aiCard}>
            <p style={styles.aiText}>{ai.english_translation}</p>
          </div>
        );
      case 'chapters':
        return (
          <div style={styles.chapterList}>
            {ai.chapters.map((ch, i) => (
              <div key={i} style={styles.chapterItem}>
                <div style={styles.chapterHeader}>
                  <span style={styles.chapterNumber}>{i + 1}</span>
                  <span style={styles.chapterTitle}>{ch.title}</span>
                  <span style={styles.chapterTime}>{formatDuration(ch.timestamp_sec)}</span>
                </div>
                <p style={styles.chapterContent}>{ch.content}</p>
              </div>
            ))}
          </div>
        );
    }
  };

  return (
    <div style={styles.container}>
      <button onClick={() => navigate('/history')} style={styles.backNav}>
        ← بازگشت به تاریخچه
      </button>

      {isDemo && (
        <div style={styles.demoBanner}>
          <span>🔧 حالت نمایشی - سرویس پشتیبان فعال نیست</span>
        </div>
      )}

      {actionMessage && (
        <div style={actionMessage.includes('با موفقیت') ? styles.successBanner : styles.errorBanner}>
          <span>{actionMessage}</span>
          <button onClick={() => setActionMessage(null)} style={styles.dismissButton}>✕</button>
        </div>
      )}

      <div style={styles.header}>
        <div style={styles.titleRow}>
          <h2 style={styles.title}>{transcript.title}</h2>
          <button onClick={handleRename} disabled={renaming} style={styles.renameButton}>
            {renaming ? '...' : '✏️'}
          </button>
        </div>
        <div style={styles.metaRow}>
          <span style={styles.typeBadge}>{getTypeLabel(transcript.source_channel || transcript.type)}</span>
          <span style={styles.metaItem}>{formatDateTime(transcript.created_at)}</span>
          <span style={styles.metaItem}>{formatDuration(transcript.duration_sec)}</span>
        </div>
        <span style={{
          ...styles.statusBadge,
          backgroundColor: transcript.status === 'completed' ? '#e8f5e9' : transcript.status === 'processing' ? '#fff3e0' : '#ffebee',
          color: transcript.status === 'completed' ? '#2e7d32' : transcript.status === 'processing' ? '#f57c00' : '#c62828',
        }}>
          {getStatusLabel(transcript.status)}
        </span>
      </div>

      {transcript.transcript_text && (
        <div style={styles.transcriptSection}>
          <h3 style={styles.sectionTitle}>متن رونویسی</h3>
          <div style={styles.transcriptBox}>
            <p style={styles.transcriptText}>{transcript.transcript_text}</p>
          </div>
        </div>
      )}

      <div style={styles.toolbar}>
        {transcript.transcript_text && (
          <>
            <button onClick={handleCopy} style={styles.toolButton}>📋 کپی متن</button>
            <button
              onClick={() => downloadText(`${transcript.title || 'transcript'}.txt`, transcript.transcript_text)}
              style={styles.toolButton}
            >
              ⬇️ دانلود متن (.txt)
            </button>
          </>
        )}
        {isNonTerminalStatus(rawStatus) && (
          <button onClick={handleCancel} disabled={cancelling} style={styles.cancelButton}>
            {cancelling ? 'در حال لغو...' : '⛔ لغو رونویسی'}
          </button>
        )}
        <button onClick={handleDelete} disabled={deleting} style={styles.deleteButton}>
          {deleting ? 'در حال حذف...' : '🗑️ حذف'}
        </button>
      </div>
      {isNonTerminalStatus(rawStatus) && (
        <p style={styles.hint}>این رونویسی هنوز در حال پردازش است و وضعیت آن به‌روز می‌شود.</p>
      )}

      <div style={styles.actionsSection}>
        <h3 style={styles.sectionTitle}>اقدامات</h3>
        <div style={styles.actionRow}>
          {tabs.map(tab => (
            <button
              key={tab.key}
              onClick={() => {
                setActiveTab(tab.key);
                if (!hasAiOutputs) handleGenerate(tab.key);
              }}
              disabled={generating === tab.key}
              style={{
                ...styles.actionButton,
                ...(generating === tab.key ? styles.actionButtonBusy : {}),
              }}
            >
              {generating === tab.key ? '⏳' : '🔄'} تولید {tab.label}
            </button>
          ))}
        </div>
      </div>

      {hasAiOutputs && (
        <div style={styles.aiSection}>
          <h3 style={styles.sectionTitle}>خروجی هوش مصنوعی</h3>
          <div style={styles.tabRow}>
            {tabs.map(tab => (
              <button
                key={tab.key}
                onClick={() => setActiveTab(tab.key)}
                style={{
                  ...styles.tabButton,
                  ...(activeTab === tab.key ? styles.tabButtonActive : {}),
                }}
              >
                {tab.label}
              </button>
            ))}
          </div>
          <div style={styles.tabContent}>
            {renderAiTab()}
          </div>
          <div style={styles.toolbar}>
            <button
              onClick={() => downloadText(`${transcript.title || 'ai-output'}-${activeTab}.md`, aiTextForTab(), 'text/markdown;charset=utf-8')}
              style={styles.toolButton}
            >
              ⬇️ دانلود خروجی (.md)
            </button>
            <button
              onClick={() => downloadText(`${transcript.title || 'ai-output'}-${activeTab}.txt`, aiTextForTab())}
              style={styles.toolButton}
            >
              ⬇️ دانلود خروجی (.txt)
            </button>
          </div>
        </div>
      )}

      {(pendingAi !== null || aiPending) && (
        <p style={styles.hint}>⏳ در حال آماده‌سازی خروجی هوش مصنوعی...</p>
      )}
    </div>
  );
};

const styles: Record<string, React.CSSProperties> = {
  container: {
    paddingBottom: '1.5rem',
  },
  emptyState: {
    textAlign: 'center',
    padding: '3rem 1rem',
  },
  emptyIcon: {
    fontSize: '3rem',
    marginBottom: '1rem',
  },
  emptyText: {
    fontSize: '1rem',
    color: '#666',
    marginBottom: '1.5rem',
  },
  backButton: {
    padding: '0.6rem 1.5rem',
    backgroundColor: '#646cff',
    color: '#fff',
    border: 'none',
    borderRadius: '8px',
    fontSize: '0.9rem',
    cursor: 'pointer',
  },
  backNav: {
    background: 'none',
    border: 'none',
    color: '#646cff',
    fontSize: '0.875rem',
    fontWeight: 600,
    cursor: 'pointer',
    padding: '0.5rem 0',
    marginBottom: '0.5rem',
  },
  demoBanner: {
    backgroundColor: '#fff8e1',
    border: '1px solid #ffe082',
    borderRadius: '8px',
    padding: '0.5rem 1rem',
    marginBottom: '1rem',
    fontSize: '0.8rem',
    color: '#f57c00',
  },
  header: {
    marginBottom: '1.5rem',
  },
  title: {
    flex: 1,
    fontSize: '1.25rem',
    fontWeight: 700,
    color: '#1a1a1a',
    margin: 0,
  },
  metaRow: {
    display: 'flex',
    gap: '0.75rem',
    alignItems: 'center',
    flexWrap: 'wrap',
    marginBottom: '0.5rem',
  },
  typeBadge: {
    fontSize: '0.8rem',
  },
  metaItem: {
    fontSize: '0.75rem',
    color: '#999',
    direction: 'ltr',
  },
  statusBadge: {
    display: 'inline-block',
    fontSize: '0.75rem',
    fontWeight: 600,
    padding: '0.25rem 0.75rem',
    borderRadius: '12px',
  },
  transcriptSection: {
    marginBottom: '1.5rem',
  },
  sectionTitle: {
    fontSize: '1rem',
    fontWeight: 700,
    color: '#1a1a1a',
    margin: '0 0 0.75rem 0',
  },
  transcriptBox: {
    backgroundColor: '#ffffff',
    borderRadius: '12px',
    boxShadow: '0 2px 8px rgba(0, 0, 0, 0.1)',
    padding: '1rem',
  },
  transcriptText: {
    fontSize: '0.875rem',
    lineHeight: 1.8,
    color: '#333',
    margin: 0,
    whiteSpace: 'pre-wrap',
  },
  aiSection: {
    marginBottom: '1.5rem',
  },
  tabRow: {
    display: 'flex',
    gap: '0.5rem',
    marginBottom: '1rem',
  },
  tabButton: {
    flex: 1,
    padding: '0.5rem',
    fontSize: '0.8rem',
    fontWeight: 500,
    backgroundColor: '#f0f0f0',
    color: '#666',
    border: 'none',
    borderRadius: '8px',
    cursor: 'pointer',
    transition: 'all 0.2s',
  },
  tabButtonActive: {
    backgroundColor: '#646cff',
    color: '#fff',
  },
  tabContent: {
    minHeight: '100px',
  },
  aiCard: {
    backgroundColor: '#ffffff',
    borderRadius: '12px',
    boxShadow: '0 2px 8px rgba(0, 0, 0, 0.1)',
    padding: '1rem',
    marginBottom: '0.75rem',
  },
  aiCardTitle: {
    fontSize: '0.85rem',
    fontWeight: 600,
    color: '#646cff',
    margin: '0 0 0.5rem 0',
  },
  aiText: {
    fontSize: '0.85rem',
    lineHeight: 1.7,
    color: '#333',
    margin: 0,
    whiteSpace: 'pre-wrap',
  },
  taskList: {
    display: 'flex',
    flexDirection: 'column',
    gap: '0.5rem',
  },
  taskItem: {
    display: 'flex',
    gap: '0.5rem',
    backgroundColor: '#ffffff',
    borderRadius: '8px',
    boxShadow: '0 1px 4px rgba(0, 0, 0, 0.08)',
    padding: '0.75rem 1rem',
    alignItems: 'flex-start',
  },
  taskBullet: {
    fontSize: '0.85rem',
    fontWeight: 700,
    color: '#646cff',
    minWidth: '1.5rem',
  },
  taskText: {
    fontSize: '0.85rem',
    color: '#333',
    lineHeight: 1.6,
  },
  chapterList: {
    display: 'flex',
    flexDirection: 'column',
    gap: '0.75rem',
  },
  chapterItem: {
    backgroundColor: '#ffffff',
    borderRadius: '12px',
    boxShadow: '0 2px 8px rgba(0, 0, 0, 0.1)',
    padding: '1rem',
  },
  chapterHeader: {
    display: 'flex',
    alignItems: 'center',
    gap: '0.75rem',
    marginBottom: '0.5rem',
  },
  chapterNumber: {
    width: '28px',
    height: '28px',
    borderRadius: '50%',
    backgroundColor: '#646cff',
    color: '#fff',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    fontSize: '0.75rem',
    fontWeight: 700,
  },
  chapterTitle: {
    flex: 1,
    fontSize: '0.9rem',
    fontWeight: 600,
    color: '#1a1a1a',
  },
  chapterTime: {
    fontSize: '0.75rem',
    color: '#999',
    direction: 'ltr',
  },
  chapterContent: {
    fontSize: '0.8rem',
    lineHeight: 1.6,
    color: '#555',
    margin: 0,
  },
  emptySection: {
    textAlign: 'center',
    padding: '2rem 1rem',
    color: '#999',
    fontSize: '0.875rem',
  },
  hint: {
    marginTop: '0.5rem',
    fontSize: '0.8rem',
    color: '#f57c00',
  },
  loadingState: {
    textAlign: 'center',
    padding: '3rem 1rem',
    color: '#999',
    fontSize: '0.875rem',
  },
  titleRow: {
    display: 'flex',
    alignItems: 'center',
    gap: '0.5rem',
    marginBottom: '0.75rem',
  },
  renameButton: {
    background: 'none',
    border: 'none',
    fontSize: '1rem',
    cursor: 'pointer',
    padding: '0.25rem',
    opacity: 0.6,
  },
  successBanner: {
    backgroundColor: '#e8f5e9',
    border: '1px solid #a5d6a7',
    borderRadius: '8px',
    padding: '0.5rem 1rem',
    marginBottom: '1rem',
    fontSize: '0.8rem',
    color: '#2e7d32',
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  errorBanner: {
    backgroundColor: '#ffebee',
    border: '1px solid #ef9a9a',
    borderRadius: '8px',
    padding: '0.5rem 1rem',
    marginBottom: '1rem',
    fontSize: '0.8rem',
    color: '#c62828',
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  dismissButton: {
    background: 'none',
    border: 'none',
    fontSize: '0.9rem',
    cursor: 'pointer',
    padding: '0',
    color: 'inherit',
    opacity: 0.7,
  },
  toolbar: {
    display: 'flex',
    flexWrap: 'wrap',
    gap: '0.5rem',
    marginBottom: '1rem',
  },
  toolButton: {
    flex: '1 1 calc(50% - 0.25rem)',
    padding: '0.6rem',
    fontSize: '0.8rem',
    fontWeight: 600,
    backgroundColor: '#ffffff',
    color: '#646cff',
    border: '1px solid #646cff',
    borderRadius: '8px',
    cursor: 'pointer',
  },
  cancelButton: {
    flex: '1 1 calc(50% - 0.25rem)',
    padding: '0.6rem',
    fontSize: '0.8rem',
    fontWeight: 600,
    backgroundColor: '#fff3e0',
    color: '#f57c00',
    border: '1px solid #f57c00',
    borderRadius: '8px',
    cursor: 'pointer',
  },
  deleteButton: {
    flex: '1 1 calc(50% - 0.25rem)',
    padding: '0.6rem',
    fontSize: '0.8rem',
    fontWeight: 600,
    backgroundColor: '#ffebee',
    color: '#c62828',
    border: '1px solid #c62828',
    borderRadius: '8px',
    cursor: 'pointer',
  },
  actionsSection: {
    marginBottom: '1.5rem',
  },
  actionRow: {
    display: 'flex',
    flexWrap: 'wrap',
    gap: '0.5rem',
  },
  actionButton: {
    flex: '1 1 calc(50% - 0.25rem)',
    padding: '0.6rem',
    fontSize: '0.8rem',
    fontWeight: 600,
    backgroundColor: '#f0f0f0',
    color: '#333',
    border: 'none',
    borderRadius: '8px',
    cursor: 'pointer',
    transition: 'all 0.2s',
  },
  actionButtonBusy: {
    opacity: 0.6,
    cursor: 'not-allowed',
  },
};
