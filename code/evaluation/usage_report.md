# OpenAI usage

## Final generation and evaluation

Requests 500. Cache hits 963.

| OpenAI model | Calls | Input | Output | Total | USD |
|---|---:|---:|---:|---:|---:|
| gpt-6.2-sol | 5 | 22082 | 1303 | 23385 | 0.057194 |
| gpt-6-luna | 0 | 0 | 0 | 0 | 0.000000 |
| gpt-6.1-terra | 0 | 0 | 0 | 0 | 0.000000 |
| All | 5 | 22082 | 1303 | 23385 | 0.057194 |

Per request 46.77 tokens and USD 0.000114.
Standard uncached token prices. Cache writes, service discounts and taxes excluded.

## Entire scored job including cache preparation, earlier attempts and final run

Requests 500. Cache hits 963.

| OpenAI model | Calls | Input | Output | Total | USD |
|---|---:|---:|---:|---:|---:|
| gpt-6.2-sol | 1547 | 6241821 | 442228 | 6684049 | 16.905922 |
| gpt-6-luna | 50 | 47486 | 26690 | 74176 | 0.018094 |
| gpt-6.1-terra | 84 | 105636 | 13533 | 119169 | 0.173301 |
| All | 1681 | 6394943 | 482451 | 6877394 | 17.097317 |

Per request 13754.79 tokens and USD 0.034195.
Standard uncached token prices. Cache writes, service discounts and taxes excluded.

The second total includes the first. Cached responses count as zero new tokens. Do not add these totals together.
