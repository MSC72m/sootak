# Bale Wallet Payment Contract (v1)

Source of truth: the official Bale bot docs, payments section —
<https://docs.bale.ai/#پرداخت> (fetched and verified 2026-07-20).

This note pins the parts of the Bale wallet (کیف‌پول) contract that Sootak's
`BaleWalletAdapter` (`src/sootak/modules/billing/infrastructure/payment_adapters.py`)
depends on, so the currency/unit handling cannot silently drift.

## 1. Currency and amount unit (the important one)

From the documented types:

| Object | Field | Documented meaning (verbatim) | English |
| --- | --- | --- | --- |
| `LabeledPrice` | `amount` (Integer) | «قیمت محصول در واحد **ریال** (عدد صحیح)» | product price **in Rial**, a whole integer |
| `PreCheckoutQuery` | `currency` (String) | «واحد قیمت. **ریال (IRR)**» | price unit is **Rial (IRR)** |
| `SuccessfulPayment` | `currency` (String) | «واحد قیمت. **ریال (IRR)**» | price unit is **Rial (IRR)** |
| `Transaction` | `amount` (Integer) | «مبلغ تراکنش به واحد **ریال** (عدد صحیح)» | transaction amount **in Rial**, a whole integer |

**Conclusion:** Bale expects `currency = "IRR"` and `prices[].amount` expressed
in **whole Rial**. There is **no sub-unit / exponent** (unlike Telegram's
`sendInvoice`, where the amount is in the currency's smallest unit / minor units).
The Rial amount is a plain integer of Rial.

### Sootak conversion — CONFIRMED CORRECT

Sootak stores prices in **Toman**. 1 Toman = 10 Rial. The adapter therefore
converts at the gateway boundary:

```
amount_rial = amount_toman * TOMAN_TO_RIAL   # TOMAN_TO_RIAL = 10
```

and sends `currency="IRR"`. This matches the documented Rial unit exactly, so the
existing behavior (`currency="IRR"`, Toman ×10) is **correct** and was **not**
changed. It is also consistent with the Zarinpal boundary
(`docs/payments/zarinpal-contract-v1.md` §2).

Worked examples (pinned in tests):

| Plan | Stored price (Toman) | Sent amount (Rial) |
| --- | --- | --- |
| `plan_basic` | 50,000 | 500,000 |
| `plan_pro` | 200,000 | 2,000,000 |

Regression coverage:

* `tests/billing/regressions/test_bale_invoice_amount_pinned.py` — pins the
  **hard literal** Rial amounts above, end-to-end through `PaymentService` on the
  real Docker-backed DB (Bale bot API mocked as the only un-owned boundary). This
  catches a change to `TOMAN_TO_RIAL` or a dropped conversion, which the
  constant-relative assertions elsewhere cannot.
* `tests/billing/regressions/test_bale_invoice_amount.py` — BUG-21 unit-level
  guard (1,000 Toman → 10,000 Rial).
* `tests/integration/payment/test_bale_wallet.py::TestBaleWalletObservableOutcomes`
  — behavior tests for currency/amount, pre-checkout, and idempotent crediting.

## 2. sendInvoice parameters (used by the adapter)

`sendInvoice` (POST `https://tapi.bale.ai/bot<token>/METHOD`):

| Param | Type | Required | Notes |
| --- | --- | --- | --- |
| `chat_id` | String/Integer | yes | target chat |
| `title` | String | yes | 1–32 chars |
| `description` | String | yes | 1–255 chars |
| `payload` | String | yes | 1–128 bytes; opaque, returned in `SuccessfulPayment` — used to correlate the transaction |
| `provider_token` | String | yes | wallet payment token from [@botfather](https://ble.ir/botfather); test token `WALLET-TEST-1111111111111111` behaves like the real one but transfers no money |
| `prices` | array of `LabeledPrice` | yes | sum is the final amount; each amount in **Rial** |
| `photo_url` | String | no | product image |
| `reply_to_message_id` | Integer | no | |

## 3. Confirmation flow

1. `sendInvoice` → user pays.
2. Bale sends an update with `pre_checkout_query`. The bot **must** answer
   `answerPreCheckoutQuery` within **10 seconds**, `ok=true` to proceed or
   `ok=false` (with `error_message`) to reject — otherwise the payment is
   cancelled. Sootak answers `ok=false` for unknown/invalid/duplicate
   transactions so the user is not charged.
3. Success is confirmed **only** by a message carrying `SuccessfulPayment`
   (receiving `pre_checkout_query` alone is **not** confirmation). `invoice_payload`
   echoes the `sendInvoice` payload; `provider_payment_charge_id` is the wallet
   tracking id.

## 4. Live connectivity check

`getMe` (`GET https://tapi.bale.ai/bot<token>/getMe`) verified with the
configured `BALE_BOT_TOKEN` (referenced by name; value not shown):

* `ok = true`
* bot username: `sootakbot`
* bot id: `2077700068`

The `provider_token` is read from config as `bale_payment_provider_token`
(`src/sootak/common/config.py`), threaded through `build_billing_config` into the
`BillingConfig` DTO, and consumed by `BaleWalletAdapter`
(`self._provider_token = self._settings.bale_payment_provider_token`), which is
composed into the `PaymentService` registry via `build_payment_service` in the
composition root (`src/sootak/platform/container/billing_adapters.py`).
