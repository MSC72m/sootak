# Zarinpal Payment Contract (v1)

Wave 0 / Task 1 spike for the Production Readiness & Billing Overhaul (Requirement 6).

Status: **VERIFIED LIVE**. Every JSON shape and code below was captured from the real Zarinpal v4
**sandbox** on 2026-07-19 using **random-UUID `merchant_id` values** (no real credentials). The full
end-to-end flow (request → StartPay → payer confirm → verify → re-verify) succeeded, returning a real
`ref_id`. Fixtures for offline replay live in `tests/fixtures/zarinpal/`.

## 1. Endpoints & base URLs

| Purpose | Method | Sandbox URL | Live URL |
|---|---|---|---|
| Payment request | POST | `https://sandbox.zarinpal.com/pg/v4/payment/request.json` | `https://payment.zarinpal.com/pg/v4/payment/request.json` |
| Payment verify | POST | `https://sandbox.zarinpal.com/pg/v4/payment/verify.json` | `https://payment.zarinpal.com/pg/v4/payment/verify.json` |
| Start pay (redirect payer) | GET (browser) | `https://sandbox.zarinpal.com/pg/StartPay/{authority}` | `https://payment.zarinpal.com/pg/StartPay/{authority}` |

Content type is `application/json` for both request and verify.

## 2. Amount unit — CRITICAL

Zarinpal v4 amounts are denominated in **Rial**. Sootak stores prices in **Toman**, so the adapter
**MUST multiply by 10** (`amount_rial = amount_toman * 10`) when building both the request and the
verify payloads. The verify amount must equal the request amount, and Sootak must additionally verify
the gateway-reported amount matches the transaction before crediting (Req 6.4).

## 3. Payment request

### Request body
```json
{
  "merchant_id": "3193edad-27ac-4cf5-8423-0116521f831d",
  "amount": 10000,
  "description": "Sootak credit top-up",
  "callback_url": "https://your-host/v1/internal/payments/zarinpal/callback",
  "metadata": {"mobile": "09xxxxxxxxx", "email": "a@b.c"}
}
```
- `merchant_id` (string, required): must be **36 characters** (a UUID). In sandbox **any random UUID
  works** — this is what makes the spike possible without credentials.
- `amount` (int, required, **Rial**): sandbox accepts small amounts (tested 10000 and 1000 Rial, both
  returned code 100).
- `description` (string, required).
- `callback_url` (string, required).
- `metadata` (object, optional).

### Success response (HTTP 200) — code 100
```json
{
  "data": {
    "authority": "S00000000000000000000000000000e3vqwl",
    "fee": 1000,
    "fee_type": "Merchant",
    "code": 100,
    "message": "Success"
  },
  "errors": []
}
```
- `data.code == 100` → success. Extract `data.authority` (**36 chars**, sandbox authorities start with
  `S` + zero padding).
- Build the redirect: `{StartPay base}/{authority}`.
- On success, `errors` is an **empty array `[]`**.

## 4. StartPay + callback

The payer is redirected to `StartPay/{authority}`. In the sandbox this renders a test card page with
**Approve (OK)** and **Cancel (NOK)** links. After the payer acts, Zarinpal redirects the browser back
to the merchant `callback_url` with **query-string** parameters (not a JSON body):

```
{callback_url}?Authority=S0000000000000000000000000000036p876&Status=OK
```
- `Status=OK` → payer approved; the merchant **must still call verify** server-side.
- `Status=NOK` → payer cancelled/failed; no verify, credit nothing.

> Note the query params are PascalCase: `Authority`, `Status`. The current code reads lowercase
> `authority`/`status` from callback_data — that mapping must be handled in Task 12.

## 5. Payment verify

### Request body
```json
{
  "merchant_id": "3193edad-27ac-4cf5-8423-0116521f831d",
  "amount": 10000,
  "authority": "S0000000000000000000000000000036p876"
}
```
`amount` must match the original request amount (in Rial).

### Success response (HTTP 200) — code 100 (first verify)
```json
{
  "data": {
    "wages": null,
    "code": 100,
    "message": "Paid",
    "card_hash": "0866A6EAEA5CB085E4CF6EF19296BF19647552DD5F96F1E530DB3AE61837EFE7",
    "card_pan": "999999******9999",
    "ref_id": 275350001,
    "fee_type": "Merchant",
    "fee": 1000,
    "shaparak_fee": 1200,
    "order_id": null
  },
  "errors": []
}
```
- `ref_id` is an **integer** (e.g. `275350001`) — persist it on the transaction (Req 6.5). Note the
  current adapter assumes a string-ish value; JSON gives an int.
- `card_pan` is masked; sandbox test PAN is `999999******9999`.

### Idempotent success (HTTP 200) — code 101 (re-verify same authority)
```json
{
  "data": {
    "wages": null,
    "code": 101,
    "message": "Verified",
    "card_hash": "0866A6EAEA5CB085E4CF6EF19296BF19647552DD5F96F1E530DB3AE61837EFE7",
    "card_pan": "999999******9999",
    "ref_id": 275350001,
    "fee_type": "Merchant",
    "fee": 1000,
    "shaparak_fee": 1200,
    "order_id": null
  },
  "errors": []
}
```
- Verifying the **same authority a second time** returns **code 101** with the **same `ref_id`**.
- **Treat 101 as an idempotent success** (Req 6.3): the payment is genuinely paid, but Sootak must
  **not double-credit**. Idempotency must be enforced on Sootak's side (transaction row lock +
  ledger idempotency key), because the gateway will happily keep returning 101.

## 6. Response envelope shapes

| Outcome | HTTP | `data` | `errors` | where the code lives |
|---|---|---|---|---|
| Success | 200 | object with `code`/`message`(+`ref_id` on verify) | `[]` (empty array) | `data.code` |
| Error / validation | 401 / 422 | `{}` (empty object) | object `{message, code, validations}` | `errors.code` |

**Parsing rule:** read `data.code` when `data` is a non-empty object; otherwise read `errors.code`.
Do not assume `errors` is always a dict or always a list — success uses `[]`, errors use `{}`.

## 7. Code handling

| Code | HTTP | Meaning | Sootak action |
|---|---|---|---|
| **100** | 200 | Success (request created / payment paid on verify) | Proceed: use `authority` (request) or credit + persist `ref_id` (verify). |
| **101** | 200 | Already verified | Idempotent success — confirm paid, **do not double-credit**. |
| **-9** | 422 | Validation error (bad `merchant_id` length, missing `amount`, bad `authority` length, …) | Non-retryable client error; return structured error. |
| **-51** | 401 | Session not valid / not an active paid session (verify before/without payment) | Failure; credit nothing. |

### Additional documented v4 codes (not all reproducible in sandbox; from Zarinpal docs)
Captured from docs for completeness — offline fake should map these too:

| Code | Meaning |
|---|---|
| -10 | Merchant IP or merchant is not valid / terminal problem |
| -11 | Merchant is not active — contact support |
| -12 | Too many attempts — try later (rate limited) |
| -15 | Terminal is suspended — contact support |
| -16 | Merchant level is lower than silver |
| -30 | Terminal not allowed to accept this service/wage |
| -31 | Wallet/bank account not connected — contact support |
| -33 | Amount mismatch (paid amount ≠ requested) |
| -34 | Amount exceeds the allowed limit |
| -40 | Invalid `extra_params` / additional data |
| -50 | Verify amount ≠ paid amount |
| -52 | Unexpected gateway error — contact support |
| -53 | Payment belongs to another merchant |
| -54 | Authority is invalid/expired |

> `-50`/`-33`/`-54` are the amount-tamper / expiry cases the adapter must fail closed on (Req 6.4).

## 8. Implications for the billing implementation (Task 11 / 12)

1. Toman→Rial ×10 at both request and verify boundaries (currently the adapter sends the raw stored
   value as `amount` — a 10× under-charge risk noted in the design's "Confirmed Findings").
2. Parse `data.code`/`errors.code` per the envelope rule above; the current adapter reads
   `errors.get("code")` assuming a dict, which breaks on the `[]` success shape and misreads
   validation errors.
3. Treat **101 as success** (current code treats non-100 verify as failure → Req 6.3 defect).
4. Persist `ref_id` (integer) on the transaction (Req 6.5).
5. Enforce exactly-once crediting on Sootak's side (row lock + ledger idempotency key), since 101 is
   returned indefinitely (Req 6.6).
6. Callback params are `Authority`/`Status` (PascalCase, query string), `Status=OK|NOK`.

## 9. Fake vs live sandbox — recommendation

**The live sandbox suffices** for proving the contract and is used by the network-marked integration
test (`tests/integration/payment/test_zarinpal_sandbox_live.py`). However, an **offline fake is still
required** for the everyday suite because:

- The live sandbox needs outbound network and is skipped in offline/CI-parity-off environments.
- Reproducing **code 101** live requires driving the StartPay HTML confirm step (browser-like), which
  is fragile for routine unit/integration runs.
- Error codes like -50/-33/-54 are not reliably reproducible on demand in sandbox.

Therefore: keep a fixture-backed fake (fed by `tests/fixtures/zarinpal/`) as the primary offline
boundary for all v4 codes, and keep **one** live-sandbox test (this spike's test) as the real-contract
proof, matching Req 10.5.

## 10. Reproduction

```bash
# Live end-to-end proof (needs network); prints a real authority and ref_id
uv run pytest tests/integration/payment/test_zarinpal_sandbox_live.py -m payment -s
```
Skips automatically (does not fail) when `sandbox.zarinpal.com:443` is unreachable.
