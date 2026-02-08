# n8n flows

This folder contains importable n8n workflows for FWAI Codex AI Call.

## Required env var in n8n
Set `FWAI_APP_URL` in n8n (Settings -> Environment Variables):
- Example: https://your-public-url

## Workflows
1) `fwai_start_call.json`
   - Webhook path: `/webhook/fwai_start_call`
   - Forwards payload to `{FWAI_APP_URL}/webhooks/start_call`

2) `fwai_call_end.json`
   - Webhook path: `/webhook/fwai_call_end`
   - Receives end-of-call summary + transcript

3) `fwai_call_turn.json`
   - Webhook path: `/webhook/fwai_call_turn`
   - Receives per-turn Q/A (optional)

## App webhook mapping
- Prefer setting `n8n_end_webhook_url` and `n8n_turn_webhook_url` in each client config.
- `.env` values are used only as defaults when client config does not set them.

## Sample start payload
```
{
  "phone_number": "+91XXXXXXXXXX",
  "client_name": "fwai",
  "customer_name": "Priya"
}
```