# OpenAI usage

## Final generation and evaluation

Requests 500. Cache hits 52.

| OpenAI model | Calls | Input | Output | Total | USD |
|---|---:|---:|---:|---:|---:|
| gpt-6.2-sol | 5 | 17487 | 2401 | 19888 | 0.058984 |
| gpt-6-luna | 0 | 0 | 0 | 0 | 0.000000 |
| gpt-6.1-terra | 0 | 0 | 0 | 0 | 0.000000 |
| All | 5 | 17487 | 2401 | 19888 | 0.058984 |

Per request 39.78 tokens and USD 0.000118.
Standard uncached token prices. Cache writes, service discounts and taxes excluded.

## Entire scored job including cache preparation, earlier attempts and final run

Requests 500. Cache hits 52.

| OpenAI model | Calls | Input | Output | Total | USD |
|---|---:|---:|---:|---:|---:|
| gpt-6.2-sol | 1671 | 6716820 | 488103 | 7204923 | 18.314670 |
| gpt-6-luna | 50 | 47486 | 26690 | 74176 | 0.018094 |
| gpt-6.1-terra | 96 | 126457 | 16051 | 142508 | 0.206712 |
| All | 1817 | 6890763 | 530844 | 7421607 | 18.539476 |

Per request 14843.21 tokens and USD 0.037079.
Standard uncached token prices. Cache writes, service discounts and taxes excluded.

The second total includes the first. Cached responses count as zero new tokens. Do not add these totals together.
