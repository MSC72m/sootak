import { afterEach, describe, expect, it, vi } from 'vitest';

function fakeWebApp(platformName: string) {
  return {
    initData: 'signed',
    initDataUnsafe: { user: { id: 1, first_name: 'T' } },
    version: '1',
    platform: platformName,
    colorScheme: 'light',
    themeParams: {},
    isExpanded: true,
    viewportHeight: 800,
    viewportStableHeight: 800,
    headerColor: '',
    backgroundColor: '',
    isClosingConfirmationEnabled: false,
    MainButton: { setText: vi.fn(), onClick: vi.fn(), show: vi.fn(), hide: vi.fn() },
    ready: vi.fn(),
    expand: vi.fn(),
    close: vi.fn(),
    enableClosingConfirmation: vi.fn(),
    disableClosingConfirmation: vi.fn(),
    onEvent: vi.fn(),
    offEvent: vi.fn(),
    sendData: vi.fn(),
    openLink: vi.fn(),
    openTelegramLink: vi.fn(),
    openInvoice: vi.fn(),
    showPopup: vi.fn(),
    showAlert: vi.fn(),
    showConfirm: vi.fn(),
    showScanQrPopup: vi.fn(),
    closeScanQrPopup: vi.fn(),
    readTextFromClipboard: vi.fn(),
    requestWriteAccess: vi.fn(),
    requestContact: vi.fn(),
    setHeaderColor: vi.fn(),
    setBackgroundColor: vi.fn(),
  };
}

describe('platform detection', () => {
  afterEach(() => {
    vi.resetModules();
    delete (window as unknown as Record<string, unknown>).Bale;
    delete (window as unknown as Record<string, unknown>).Telegram;
  });

  it('detects Bale when window.Bale exists', async () => {
    (window as unknown as Record<string, unknown>).Bale = { WebApp: fakeWebApp('bale') };
    const { webApp } = await import('../webApp');
    webApp.initialize();
    expect(webApp.getPlatform()).toBe('bale');
    expect(webApp.getInitData()).toBe('signed');
  });

  it('detects Telegram when only window.Telegram exists', async () => {
    (window as unknown as Record<string, unknown>).Telegram = { WebApp: fakeWebApp('telegram') };
    const { webApp } = await import('../webApp');
    webApp.initialize();
    expect(webApp.getPlatform()).toBe('telegram');
  });

  it('falls back to browser with no SDK', async () => {
    const { webApp } = await import('../webApp');
    webApp.initialize();
    expect(webApp.getPlatform()).toBe('browser');
    expect(webApp.isAvailable()).toBe(false);
  });
});
