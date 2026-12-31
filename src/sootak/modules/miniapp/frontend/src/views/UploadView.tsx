import React, { useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { apiClient, ApiError } from '../services/apiClient';
import { webApp } from '../services/webApp';

const CONTENT_TYPES: Record<string, string> = {
  '.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.ogg': 'audio/ogg', '.opus': 'audio/opus',
  '.m4a': 'audio/mp4', '.mp4': 'video/mp4', '.webm': 'video/webm', '.mov': 'video/quicktime',
  '.mkv': 'video/x-matroska', '.flac': 'audio/flac', '.aac': 'audio/aac',
};

function contentTypeFor(file: File): string {
  if (file.type) return file.type;
  const name = file.name.toLowerCase();
  const ext = ACCEPTED_EXTENSIONS.find((e) => name.endsWith(e));
  return (ext && CONTENT_TYPES[ext]) || 'application/octet-stream';
}

function sourceChannel(): string {
  const platform = webApp.getPlatform();
  return platform === 'bale' || platform === 'telegram' ? platform : 'web';
}
import { formatNumber } from '../utils/persian';

const PART_SIZE = 8 * 1024 * 1024; // 8MB parts
const MAX_FILE_SIZE = 500 * 1024 * 1024; // 500MB client-side guard

const ACCEPTED_EXTENSIONS = [
  '.mp3', '.wav', '.ogg', '.m4a', '.mp4', '.webm', '.opus', '.flac', '.aac', '.mov', '.mkv',
];

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${formatNumber(bytes)} بایت`;
  if (bytes < 1024 * 1024) return `${formatNumber(Math.round(bytes / 1024))} کیلوبایت`;
  return `${formatNumber(Math.round((bytes / (1024 * 1024)) * 10) / 10)} مگابایت`;
}

function validateFile(file: File): string | null {
  if (file.size === 0) {
    return 'فایل انتخاب‌شده خالی است. لطفاً یک فایل صوتی یا ویدیویی معتبر انتخاب کنید.';
  }
  if (file.size > MAX_FILE_SIZE) {
    return `حجم فایل (${formatSize(file.size)}) بیش از حد مجاز ${formatSize(MAX_FILE_SIZE)} است. لطفاً فایل کوچک‌تری انتخاب کنید.`;
  }
  const name = file.name.toLowerCase();
  const hasAcceptedExt = ACCEPTED_EXTENSIONS.some((ext) => name.endsWith(ext));
  const isMedia = file.type.startsWith('audio/') || file.type.startsWith('video/');
  if (!isMedia && !hasAcceptedExt) {
    return 'فرمت فایل پشتیبانی نمی‌شود. لطفاً یک فایل صوتی یا ویدیویی (مثل MP3، WAV، M4A یا MP4) انتخاب کنید.';
  }
  return null;
}

/** PUT one part to its presigned URL via XHR so we can report progress. */
function putPart(url: string, blob: Blob, onProgress: (loaded: number) => void): Promise<string> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('PUT', url);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded);
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(xhr.getResponseHeader('etag') || '');
      } else {
        reject(new Error('خطا در آپلود بخشی از فایل. لطفاً دوباره تلاش کنید.'));
      }
    };
    xhr.onerror = () => reject(new Error('خطا در اتصال هنگام آپلود فایل. لطفاً دوباره تلاش کنید.'));
    xhr.send(blob);
  });
}

type UploadStatus = 'idle' | 'uploading' | 'done' | 'error';

export const UploadView: React.FC = () => {
  const navigate = useNavigate();
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [status, setStatus] = useState<UploadStatus>('idle');
  const [progress, setProgress] = useState(0);
  const [currentPart, setCurrentPart] = useState(0);
  const [totalParts, setTotalParts] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [insufficientCredit, setInsufficientCredit] = useState(false);

  const handleSelect = (selected: File | null) => {
    setError(null);
    setInsufficientCredit(false);
    setProgress(0);
    setCurrentPart(0);
    setTotalParts(0);
    if (!selected) {
      setFile(null);
      return;
    }
    const validation = validateFile(selected);
    if (validation) {
      setFile(null);
      setError(validation);
      return;
    }
    setFile(selected);
  };

  const handleUpload = async () => {
    if (!file) return;
    setStatus('uploading');
    setError(null);
    setInsufficientCredit(false);
    setProgress(0);
    try {
      const init = await apiClient.initiateUpload(
        file.name,
        file.size,
        contentTypeFor(file),
        sourceChannel(),
      );
      const uploadId = init.upload_id;
      const expectedParts = init.total_parts || Math.ceil(file.size / PART_SIZE);
      setTotalParts(expectedParts);

      const signed = await apiClient.signUploadParts(uploadId, expectedParts);
      const parts = [...signed.parts].sort((a, b) => a.part_number - b.part_number);

      const completedParts: Array<{ part_number: number; etag: string }> = [];
      let uploadedBytes = 0;

      for (const part of parts) {
        const start = (part.part_number - 1) * PART_SIZE;
        const chunk = file.slice(start, start + PART_SIZE);
        setCurrentPart(part.part_number);
        const etag = await putPart(part.url, chunk, (loaded) => {
          setProgress(Math.min(99, Math.round(((uploadedBytes + loaded) / file.size) * 100)));
        });
        uploadedBytes += chunk.size;
        completedParts.push({ part_number: part.part_number, etag });
        setProgress(Math.round((uploadedBytes / file.size) * 100));
        // Best-effort progress report; upload continues even if it fails.
        try {
          await apiClient.reportUploadProgress(uploadId, completedParts.length);
        } catch {
          /* ignore */
        }
      }

      await apiClient.completeUpload(uploadId, completedParts);
      const created = await apiClient.createTranscription(uploadId);
      setStatus('done');
      const transcriptionId = created.id || created.transcription_id;
      if (transcriptionId) {
        navigate(`/transcript/${transcriptionId}`, { replace: true });
      } else {
        navigate('/history', { replace: true });
      }
    } catch (err) {
      setStatus('error');
      if (err instanceof ApiError && err.status === 402) {
        setInsufficientCredit(true);
        setError(err.message || 'اعتبار شما برای رونویسی این فایل کافی نیست.');
      } else {
        setError(err instanceof Error ? err.message : 'خطا در آپلود فایل. لطفاً دوباره تلاش کنید.');
      }
    }
  };

  return (
    <div style={styles.container}>
      <div style={styles.header}>
        <h2 style={styles.title}>آپلود فایل صوتی</h2>
        <p style={styles.subtitle}>فایل صوتی یا ویدیویی خود را انتخاب کنید تا رونویسی شود.</p>
      </div>

      <div style={styles.card}>
        <input
          ref={inputRef}
          type="file"
          accept="audio/*,video/*,.mp3,.wav,.ogg,.m4a,.mp4,.webm,.opus,.flac,.aac,.mov,.mkv"
          style={{ display: 'none' }}
          onChange={(e) => handleSelect(e.target.files?.[0] ?? null)}
        />

        {file ? (
          <div style={styles.fileBox}>
            <p style={styles.fileIcon}>🎵</p>
            <p style={styles.fileName}>{file.name}</p>
            <p style={styles.fileMeta}>{formatSize(file.size)}</p>
            {status !== 'uploading' && (
              <button
                onClick={() => { handleSelect(null); if (inputRef.current) inputRef.current.value = ''; }}
                style={styles.changeButton}
              >
                انتخاب فایل دیگر
              </button>
            )}
          </div>
        ) : (
          <button onClick={() => inputRef.current?.click()} style={styles.pickButton}>
            <span style={styles.pickIcon}>📁</span>
            <span>انتخاب فایل</span>
            <span style={styles.pickHint}>صوتی یا ویدیویی — حداکثر {formatSize(MAX_FILE_SIZE)}</span>
          </button>
        )}

        {status === 'uploading' && (
          <div style={styles.progressSection}>
            <div style={styles.progressTrack}>
              <div style={{ ...styles.progressBar, width: `${progress}%` }} />
            </div>
            <p style={styles.progressText}>
              در حال آپلود... {formatNumber(progress)}٪
              {totalParts > 0 && ` — بخش ${formatNumber(currentPart)} از ${formatNumber(totalParts)}`}
            </p>
          </div>
        )}

        {error && (
          <div style={styles.errorBox}>
            <p style={styles.errorText}>{error}</p>
            {insufficientCredit && (
              <button onClick={() => navigate('/plans')} style={styles.plansButton}>
                مشاهده پلن‌ها و افزایش اعتبار
              </button>
            )}
          </div>
        )}

        <button
          onClick={handleUpload}
          disabled={!file || status === 'uploading'}
          style={{
            ...styles.uploadButton,
            ...(file && status !== 'uploading' ? {} : styles.uploadButtonDisabled),
          }}
        >
          {status === 'uploading' ? 'در حال آپلود...' : status === 'done' ? 'انجام شد ✓' : 'شروع رونویسی'}
        </button>
      </div>
    </div>
  );
};

const styles: Record<string, React.CSSProperties> = {
  container: { paddingBottom: '1rem' },
  header: { marginBottom: '1rem' },
  title: { fontSize: '1.25rem', fontWeight: 700, color: '#1a1a1a', margin: '0 0 0.25rem 0' },
  subtitle: { fontSize: '0.875rem', color: '#666', margin: 0 },
  card: {
    backgroundColor: '#ffffff',
    borderRadius: '12px',
    boxShadow: '0 2px 8px rgba(0, 0, 0, 0.1)',
    padding: '1.25rem',
  },
  pickButton: {
    width: '100%',
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    gap: '0.4rem',
    padding: '1.75rem 1rem',
    backgroundColor: '#f5f5ff',
    border: '2px dashed #646cff',
    borderRadius: '12px',
    fontSize: '1rem',
    fontWeight: 600,
    color: '#646cff',
    cursor: 'pointer',
  },
  pickIcon: { fontSize: '2rem' },
  pickHint: { fontSize: '0.75rem', fontWeight: 400, color: '#999' },
  fileBox: { textAlign: 'center', padding: '0.5rem 0 1rem 0' },
  fileIcon: { fontSize: '2rem', margin: '0 0 0.5rem 0' },
  fileName: { fontSize: '0.9rem', fontWeight: 600, color: '#1a1a1a', margin: '0 0 0.25rem 0', wordBreak: 'break-all' },
  fileMeta: { fontSize: '0.8rem', color: '#999', margin: '0 0 0.75rem 0' },
  changeButton: {
    background: 'none', border: 'none', color: '#646cff', fontSize: '0.8rem',
    fontWeight: 600, cursor: 'pointer', padding: '0.25rem',
  },
  progressSection: { margin: '1rem 0' },
  progressTrack: {
    height: '10px', backgroundColor: '#f0f0f0', borderRadius: '5px', overflow: 'hidden',
  },
  progressBar: {
    height: '100%', backgroundColor: '#646cff', borderRadius: '5px', transition: 'width 0.2s',
  },
  progressText: { fontSize: '0.8rem', color: '#666', margin: '0.5rem 0 0 0', textAlign: 'center' },
  errorBox: {
    backgroundColor: '#ffebee', border: '1px solid #ef9a9a', borderRadius: '8px',
    padding: '0.75rem 1rem', margin: '1rem 0', textAlign: 'center',
  },
  errorText: { fontSize: '0.85rem', color: '#c62828', margin: '0 0 0.5rem 0', lineHeight: 1.6 },
  plansButton: {
    backgroundColor: '#c62828', color: '#fff', border: 'none', borderRadius: '8px',
    padding: '0.5rem 1.25rem', fontSize: '0.85rem', fontWeight: 600, cursor: 'pointer',
  },
  uploadButton: {
    width: '100%', backgroundColor: '#646cff', color: 'white', border: 'none',
    borderRadius: '8px', padding: '0.75rem', fontSize: '0.9rem', fontWeight: 600,
    cursor: 'pointer', marginTop: '0.5rem',
  },
  uploadButtonDisabled: { backgroundColor: '#bdbdbd', cursor: 'not-allowed' },
};
