import { expect, test } from '@playwright/test';

/**
 * MiniApp browser e2e: real built app in Chromium, backend API fulfilled via
 * route interception with contract-shaped fixtures. The Bale WebApp global
 * is stubbed the way the Bale client injects it (initData + ready/expand).
 */

const BALE_INIT_DATA =
  'auth_date=1700000000&hash=playwright&user=%7B%22id%22%3A555111%2C%22first_name%22%3A%22Playwright%22%7D';

async function stubBaleWebApp(page: import('@playwright/test').Page): Promise<void> {
  // Block the real SDK scripts: they would overwrite the stubbed globals.
  await page.route('**tapi.bale.ai/**', (route) => route.fulfill({ body: '' }));
  await page.route('**telegram.org/**', (route) => route.fulfill({ body: '' }));
  await page.addInitScript((initData: string) => {
    const noop = () => undefined;
    const mainButton = {
      text: '', color: '', textColor: '', isVisible: false, isActive: true,
      isProgressVisible: false, setText: noop, onClick: noop, offClick: noop,
      show: noop, hide: noop, enable: noop, disable: noop, showProgress: noop,
      hideProgress: noop, setParams: noop,
    };
    const backButton = {
      isVisible: false, onClick: noop, offClick: noop, show: noop, hide: noop,
    };
    (window as unknown as { Bale: unknown }).Bale = {
      WebApp: {
        initData,
        initDataUnsafe: { user: { id: 555111, first_name: 'Playwright' } },
        version: '1.0',
        platform: 'bale',
        colorScheme: 'light',
        themeParams: {},
        isExpanded: true,
        viewportHeight: 844,
        viewportStableHeight: 844,
        headerColor: '',
        backgroundColor: '',
        isClosingConfirmationEnabled: false,
        MainButton: mainButton,
        BackButton: backButton,
        HapticFeedback: { impactOccurred: noop, notificationOccurred: noop, selectionChanged: noop },
        ready: noop,
        expand: noop,
        close: noop,
        enableClosingConfirmation: noop,
        disableClosingConfirmation: noop,
        setHeaderColor: noop,
        setBackgroundColor: noop,
      },
    };
  }, BALE_INIT_DATA);
}

const TRANSCRIPT_ITEM = {
  id: 'trn_pw_1',
  title: 'Playwright Voice Note',
  status: 'completed',
  source_channel: 'bale',
  duration_sec: 42,
  progress_percentage: 100,
  created_at: '2026-01-01T10:00:00Z',
  updated_at: '2026-01-01T10:01:00Z',
  completed_at: '2026-01-01T10:01:00Z',
  canceled_at: null,
  failure_cause: null,
  failure_message: null,
};

test('outside Bale/Telegram the app explains it must be opened in a messenger', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByText('مینی‌اپ باید از داخل بله یا تلگرام باز شود')).toBeVisible();
  await expect(page.getByRole('button', { name: 'تلاش مجدد' })).toBeVisible();
});

test('bale session lists history and opens transcript detail', async ({ page }) => {
  await stubBaleWebApp(page);

  await page.route('**/v1/miniapp/auth/exchange', async (route) => {
    await route.fulfill({
      json: { token: 'pw-token', user_id: 'bale:555111', bale_user_id: '555111', provider: 'bale' },
    });
  });
  await page.route('**/v1/miniapp/transcriptions?**', async (route) => {
    await route.fulfill({
      json: { transcriptions: [TRANSCRIPT_ITEM], total: 1, limit: 50, offset: 0 },
    });
  });
  await page.route('**/v1/miniapp/transcriptions/trn_pw_1', async (route) => {
    await route.fulfill({
      json: {
        ...TRANSCRIPT_ITEM,
        transcript_text: 'hello from the playwright pipeline',
        ai_outputs: null,
      },
    });
  });

  await page.goto('/');
  const cardTitle = page.getByText('Playwright Voice Note');
  await expect(cardTitle).toBeVisible();

  await cardTitle.click();
  await expect(page.getByText('hello from the playwright pipeline')).toBeVisible();
});

test('balance view renders plan and credits from the API', async ({ page }) => {
  await stubBaleWebApp(page);

  await page.route('**/v1/miniapp/auth/exchange', async (route) => {
    await route.fulfill({
      json: { token: 'pw-token', user_id: 'bale:555111', bale_user_id: '555111', provider: 'bale' },
    });
  });
  await page.route('**/v1/miniapp/transcriptions?**', async (route) => {
    await route.fulfill({ json: { transcriptions: [], total: 0, limit: 50, offset: 0 } });
  });
  await page.route('**/v1/miniapp/balance', async (route) => {
    await route.fulfill({
      json: {
        balance: { total_credits: 100, available_credits: 80, reserved_credits: 20, equivalent_minutes: 12.5 },
        current_plan: {
          id: 'plan_pro',
          name: 'Pro',
          name_fa: 'پلن حرفه‌ای',
          tier: 'pro',
          expires_at: null,
          features: {},
        },
        usage_summary: null,
      },
    });
  });

  await page.goto('/balance');
  await expect(page.getByText('پلن حرفه‌ای')).toBeVisible();
});
