import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiClient } from '../apiClient';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('apiClient', () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    localStorage.clear();
    fetchMock.mockReset();
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('exchangeInitData sends the platform so the backend picks the right adapter', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({
        token: 'jwt-1',
        user_id: 'telegram:1',
        bale_user_id: '1',
        provider: 'telegram',
        provider_user_id: '1',
      }),
    );
    const res = await apiClient.exchangeInitData('signed-blob', 'telegram');
    expect(res.provider).toBe('telegram');
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(JSON.parse(init.body as string)).toEqual({
      init_data: 'signed-blob',
      platform: 'telegram',
    });
  });

  it('getTransaction falls back to the list endpoint on 404', async () => {
    apiClient.setToken('jwt-1');
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ detail: 'not found' }, 404))
      .mockResolvedValueOnce(
        jsonResponse({
          transactions: [
            { id: 'txn_1', type: 'top_up', amount_toman: 100, credits_added: 10, payment_method: 'zarinpal', status: 'pending', created_at: '2026-01-01T00:00:00Z' },
          ],
          total: 1,
          limit: 50,
          offset: 0,
        }),
      );
    const txn = await apiClient.getTransaction('txn_1');
    expect(txn?.id).toBe('txn_1');
  });

  it('401 clears the token and notifies listeners', async () => {
    apiClient.setToken('jwt-1');
    const onUnauthorized = vi.fn();
    window.addEventListener('sootak:unauthorized', onUnauthorized);
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'expired' }, 401));
    await expect(apiClient.getBalance()).rejects.toThrow();
    expect(apiClient.getToken()).toBeNull();
    expect(onUnauthorized).toHaveBeenCalled();
    window.removeEventListener('sootak:unauthorized', onUnauthorized);
  });

  it('initiateUpload sends source_channel and content_type (backend contract)', async () => {
    apiClient.setToken('jwt-1');
    fetchMock.mockResolvedValue(jsonResponse({ upload_id: 'upl_1', total_parts: 2 }));
    await apiClient.initiateUpload('voice.ogg', 1234, 'audio/ogg', 'bale');
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(JSON.parse(init.body as string)).toEqual({
      source_channel: 'bale',
      filename: 'voice.ogg',
      content_type: 'audio/ogg',
      size_bytes: 1234,
    });
  });

  it('signUploadParts sends part_numbers and complete sends parts', async () => {
    apiClient.setToken('jwt-1');
    fetchMock.mockResolvedValue(jsonResponse({ upload_id: 'upl_1', parts: [] }));
    await apiClient.signUploadParts('upl_1', 3);
    let [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(JSON.parse(init.body as string)).toEqual({ part_numbers: [1, 2, 3] });

    fetchMock.mockResolvedValue(jsonResponse({ ok: true }));
    await apiClient.completeUpload('upl_1', [{ part_number: 1, etag: 'e1' }]);
    [, init] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(JSON.parse(init.body as string)).toEqual({
      parts: [{ part_number: 1, etag: 'e1' }],
    });
  });

  it('surfaces Persian backend error detail', async () => {
    apiClient.setToken('jwt-1');
    fetchMock.mockResolvedValue(
      jsonResponse({ detail: { message_fa: 'موجودی کافی نیست' } }, 402),
    );
    await expect(apiClient.getBalance()).rejects.toThrow('موجودی کافی نیست');
  });
});
