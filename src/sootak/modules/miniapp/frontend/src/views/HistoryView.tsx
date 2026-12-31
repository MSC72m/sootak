import React from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';
import { apiClient } from '../services/apiClient';
import { mockTranscripts } from '../data/mockData';
import { getStatusLabel, getStatusColor, getStatusBgColor, getTypeLabel, formatDuration, apiTranscriptToDisplay, isNonTerminalStatus } from '../utils/transcriptDisplay';
import { ErrorMessage } from '../components/ErrorMessage';
import { formatDateTime, formatNumber } from '../utils/persian';
import type { DisplayTranscript } from '../utils/transcriptDisplay';

export const HistoryView: React.FC = () => {
  const navigate = useNavigate();
  const { isDemo } = useAuth();
  const [filter, setFilter] = React.useState<'all' | 'completed' | 'processing'>('all');
  const [transcripts, setTranscripts] = React.useState<DisplayTranscript[]>([]);
  const [loading, setLoading] = React.useState(true);
  const [refreshing, setRefreshing] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [totalCount, setTotalCount] = React.useState(0);

  const load = React.useCallback(async (silent = false) => {
    if (silent) setRefreshing(true); else setLoading(true);
    try {
      const resp = await apiClient.listTranscriptions();
      setTranscripts(resp.transcriptions.map(apiTranscriptToDisplay));
      setTotalCount(resp.total);
      setError(null);
    } catch (err) {
      if (isDemo) {
        // Demo-gated fallback only (VITE_DEMO_MODE=true via AuthContext).
        setTranscripts(mockTranscripts);
        setTotalCount(mockTranscripts.length);
        setError(null);
      } else {
        setError(err instanceof Error ? err.message : 'خطا در بارگذاری تاریخچه رونویسی‌ها');
      }
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [isDemo]);

  React.useEffect(() => {
    void load();
  }, [load]);

  // Auto-refresh while any item is still non-terminal.
  const hasNonTerminal = transcripts.some(
    (t) => isNonTerminalStatus(t.raw_status) || t.status === 'processing',
  );
  React.useEffect(() => {
    if (!hasNonTerminal) return;
    const timer = setInterval(() => { void load(true); }, 5000);
    return () => clearInterval(timer);
  }, [hasNonTerminal, load]);

  const items = filter === 'all'
    ? transcripts
    : transcripts.filter(t => t.status === filter);

  return (
    <div style={styles.container}>
      {isDemo && (
        <div style={styles.demoBanner}>
          <span style={styles.demoIcon}>🔧</span>
          <span style={styles.demoText}>حالت نمایشی - سرویس پشتیبان فعال نیست</span>
        </div>
      )}

      <div style={styles.header}>
        <div style={styles.headerRow}>
          <div>
            <h2 style={styles.title}>تاریخچه رونویسی‌ها</h2>
            <p style={styles.subtitle}>{loading ? '...' : formatNumber(totalCount) + ' مورد'}</p>
          </div>
          <button
            onClick={() => void load()}
            disabled={loading || refreshing}
            style={styles.refreshButton}
          >
            {refreshing || loading ? 'در حال نوسازی...' : '🔄 نوسازی'}
          </button>
        </div>
      </div>

      {error && <ErrorMessage message={error} onRetry={() => void load()} />}

      <div style={styles.filterRow}>
        {(['all', 'completed', 'processing'] as const).map((f) => (
          <button
            key={f}
            onClick={() => setFilter(f)}
            style={{
              ...styles.filterButton,
              ...(filter === f ? styles.filterButtonActive : {}),
            }}
          >
            {f === 'all' ? 'همه' : getStatusLabel(f)}
          </button>
        ))}
      </div>

      <div style={styles.list}>
        {loading ? (
          <div style={styles.loadingState}>در حال بارگذاری...</div>
        ) : items.length === 0 && transcripts.length === 0 && !error ? (
          <div style={styles.emptyState}>
            <p style={styles.emptyIcon}>🎙️</p>
            <p style={styles.emptyTitle}>هنوز رونویسی‌ای ثبت نشده است</p>
            <p style={styles.emptyText}>برای شروع، یک فایل صوتی یا ویدیویی آپلود کنید تا رونویسی شود.</p>
            <button onClick={() => navigate('/upload')} style={styles.ctaButton}>
              آپلود فایل صوتی
            </button>
          </div>
        ) : items.length === 0 ? (
          <div style={styles.emptyState}>هیچ رونویسی یافت نشد.</div>
        ) : items.map((t) => (
          <div
            key={t.id}
            onClick={() => navigate(`/transcript/${t.id}`)}
            style={styles.card}
          >
            <div style={styles.cardHeader}>
              <div style={styles.cardTitleRow}>
                <span style={styles.typeBadge}>{getTypeLabel(t.source_channel || t.type)}</span>
                <span style={{
                  ...styles.statusBadge,
                  backgroundColor: getStatusBgColor(t.status),
                  color: getStatusColor(t.status),
                }}>
                  {getStatusLabel(t.status)}
                </span>
              </div>
              <p style={styles.cardTitle}>{t.title}</p>
            </div>
            <div style={styles.cardFooter}>
              <span style={styles.cardMeta}>{formatDateTime(t.created_at)}</span>
              <span style={styles.cardMeta}>{formatDuration(t.duration_sec)}</span>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};

const styles: Record<string, React.CSSProperties> = {
  container: {
    paddingBottom: '1rem',
  },
  demoBanner: {
    backgroundColor: '#fff8e1',
    border: '1px solid #ffe082',
    borderRadius: '8px',
    padding: '0.5rem 1rem',
    marginBottom: '1rem',
    display: 'flex',
    alignItems: 'center',
    gap: '0.5rem',
    fontSize: '0.8rem',
    color: '#f57c00',
  },
  demoIcon: {
    fontSize: '1.2rem',
  },
  demoText: {
    flex: 1,
  },
  header: {
    marginBottom: '1rem',
  },
  headerRow: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'flex-start',
    gap: '0.75rem',
  },
  refreshButton: {
    backgroundColor: '#ffffff',
    border: '1px solid #e0e0e0',
    borderRadius: '8px',
    padding: '0.4rem 0.85rem',
    fontSize: '0.8rem',
    fontWeight: 600,
    color: '#646cff',
    cursor: 'pointer',
    whiteSpace: 'nowrap',
  },
  emptyIcon: {
    fontSize: '2.5rem',
    margin: '0 0 0.75rem 0',
  },
  emptyTitle: {
    fontSize: '1rem',
    fontWeight: 600,
    color: '#1a1a1a',
    margin: '0 0 0.5rem 0',
  },
  emptyText: {
    fontSize: '0.85rem',
    color: '#666',
    margin: '0 0 1.25rem 0',
    lineHeight: 1.6,
  },
  ctaButton: {
    padding: '0.6rem 1.5rem',
    backgroundColor: '#646cff',
    color: '#fff',
    border: 'none',
    borderRadius: '8px',
    fontSize: '0.9rem',
    fontWeight: 600,
    cursor: 'pointer',
  },
  title: {
    fontSize: '1.25rem',
    fontWeight: 700,
    color: '#1a1a1a',
    margin: '0 0 0.25rem 0',
  },
  subtitle: {
    fontSize: '0.875rem',
    color: '#666',
    margin: 0,
  },
  filterRow: {
    display: 'flex',
    gap: '0.5rem',
    marginBottom: '1rem',
  },
  filterButton: {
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
  filterButtonActive: {
    backgroundColor: '#646cff',
    color: '#fff',
  },
  list: {
    display: 'flex',
    flexDirection: 'column',
    gap: '0.75rem',
  },
  card: {
    backgroundColor: '#ffffff',
    borderRadius: '12px',
    boxShadow: '0 2px 8px rgba(0, 0, 0, 0.1)',
    padding: '1rem',
    cursor: 'pointer',
    transition: 'transform 0.15s, box-shadow 0.15s',
  },
  cardHeader: {
    marginBottom: '0.75rem',
  },
  cardTitleRow: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: '0.5rem',
  },
  typeBadge: {
    fontSize: '0.75rem',
  },
  statusBadge: {
    fontSize: '0.7rem',
    fontWeight: 600,
    padding: '0.2rem 0.6rem',
    borderRadius: '12px',
  },
  cardTitle: {
    fontSize: '1rem',
    fontWeight: 600,
    color: '#1a1a1a',
    margin: 0,
  },
  cardFooter: {
    display: 'flex',
    justifyContent: 'space-between',
    fontSize: '0.75rem',
    color: '#999',
  },
  cardMeta: {
    direction: 'ltr',
  },
  loadingState: {
    textAlign: 'center',
    padding: '2rem 1rem',
    color: '#999',
    fontSize: '0.875rem',
  },
  emptyState: {
    textAlign: 'center',
    padding: '2rem 1rem',
    color: '#999',
    fontSize: '0.875rem',
  },
};
