# Evaluation

Eleven retrieval labels and seven grounding questions on synthetic demo data.
The reference provider supplies fixture drafts. Hosted model quality remains unmeasured.
Grounding uses independently labelled sources and evidence strings. Precision counts
supporting citations. Recall counts answerable questions with a supporting citation.
Faithfulness counts claims that match the reference and cite its supporting source.

| Retrieval mode | Recall@1 | Recall@5 | MRR@5 | Citation precision | Citation recall | Faithfulness | Abstention |
| --- | --- | --- | --- | --- | --- | --- | --- |
| primary, rerank | 9/11 | 11/11 | 0.909 | 5/5 | 5/5 | 5/5 | 2/2 |
| primary, no rerank | 7/11 | 11/11 | 0.803 | 5/5 | 5/5 | 5/5 | 2/2 |
| fallback, rerank | 9/11 | 11/11 | 0.909 | 5/5 | 5/5 | 5/5 | 2/2 |
| fallback, no rerank | 10/11 | 11/11 | 0.955 | 5/5 | 5/5 | 5/5 | 2/2 |

## Latency p50 / p95 (ms)

One local CPU run. Retrieval includes the rerank stage and context building.
Generation includes draft and verification for requests with context. End-to-end
covers the evaluation process from retrieval to answer assembly.

| Mode | Retrieval | Rerank | Generation | End to end |
| --- | --- | --- | --- | --- |
| primary, rerank | 233.2 / 661.7 | 66.1 / 512.9 | 0.2 / 0.8 | 233.4 / 661.9 |
| primary, no rerank | 166.9 / 192.8 | — | 0.1 / 0.2 | 167.0 / 192.9 |
| fallback, rerank | 157.5 / 601.6 | 65.6 / 506.7 | 0.2 / 0.3 | 157.7 / 601.8 |
| fallback, no rerank | 79.9 / 94.2 | — | 0.1 / 0.2 | 80.1 / 94.3 |

## OCR and ASR

- `finance_invoice_scan.png` word errors 0/8. Critical-token discrepancy 0/4.
- `finance_invoice_scan.pdf` word errors 0/8. Critical-token discrepancy 0/4.
- ASR reference at 3.40 s is within 2.77–9.58 s. Segment-start deviation 0.63 s.

## Selective filter

One-chunk scoped lookups over eight runs took 50.1 / 64.0 ms p50 / p95.
Alice received the selected chunk. Bob received zero results. Collection metadata
confirmed the configured payload indexes. This run used exact dense search and
did not measure optimizer plan selection or production-scale HNSW performance.
