import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { mockTranscripts } from '../../data/mockData';
import { HistoryView } from '../HistoryView';

vi.mock('../../contexts/AuthContext', () => ({
  useAuth: () => ({ isDemo: false, isAuthenticated: true }),
}));

vi.mock('../../services/apiClient', () => ({
  apiClient: {
    listTranscriptions: vi.fn(),
  },
}));

import { apiClient } from '../../services/apiClient';

describe('HistoryView', () => {
  beforeEach(() => {
    vi.mocked(apiClient.listTranscriptions).mockReset();
  });

  it('shows the backend error and never mock transcripts when not in demo mode', async () => {
    vi.mocked(apiClient.listTranscriptions).mockRejectedValue(new Error('سرور در دسترس نیست'));
    render(
      <MemoryRouter>
        <HistoryView />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText('سرور در دسترس نیست')).toBeInTheDocument());
    for (const mock of mockTranscripts.slice(0, 3)) {
      expect(screen.queryByText(mock.title)).not.toBeInTheDocument();
    }
  });

  it('renders real transcriptions from the API', async () => {
    vi.mocked(apiClient.listTranscriptions).mockResolvedValue({
      transcriptions: [
        {
          id: 'trn_real_1',
          title: 'جلسه واقعی',
          status: 'completed',
          source_channel: 'web',
          duration_sec: 65,
          progress_percentage: 100,
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-01T00:00:00Z',
          completed_at: '2026-01-01T00:01:00Z',
          canceled_at: null,
          failure_cause: null,
          failure_message: null,
        },
      ],
      total: 1,
      limit: 50,
      offset: 0,
    });
    render(
      <MemoryRouter>
        <HistoryView />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText('جلسه واقعی')).toBeInTheDocument());
  });
});
