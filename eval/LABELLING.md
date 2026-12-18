# Labelling tenders for the accuracy eval

1. Scrape for a while so there is a spread of documents, then pick a sample:

   ```bash
   python -m eval.sample --n 200
   ```

   This writes `eval/labels.jsonl` with `"gold": null` on every line.

2. For each line, open the `document` (a GeM bid PDF or a CPPP notice text file)
   and replace `"gold": null` with the true values. Copy the shape from
   `gold_template` on the same line (you can delete `gold_template` afterwards).

   | Field | How to fill it |
   |---|---|
   | `bid_end_datetime` | Bid submission deadline, IST, `YYYY-MM-DDTHH:MM`. Use the latest corrigendum if there is one. |
   | `estimated_value_inr` | Estimated bid / tender value in rupees (`48,00,000` → `4800000`). `null` if not stated. |
   | `emd_required` | `true` / `false`. `false` if the document says no EMD or the amount is 0. |
   | `emd_amount_inr` | EMD in rupees, `null` if none. |
   | `eligibility.min_avg_annual_turnover_inr` | Minimum average annual turnover in rupees (`30 Lakh` → `3000000`). |
   | `eligibility.min_experience_years` | Years of past experience required. |
   | `eligibility.mse_exemption` | Are MSEs exempt from experience and turnover? `null` if the document doesn't say. |
   | `eligibility.startup_exemption` | Same for startups. |

   Use `null` only when the document really doesn't state the value: the eval
   counts a value extracted where the label is `null` as wrong.

3. Label from the document, not from the model's output, so the labels don't
   inherit its mistakes. If a second person can check a slice (say 20 tenders),
   note how often you disagreed: that's the noise floor for the accuracy number.

4. Score:

   ```bash
   python -m eval.evaluate              # fresh extraction on every labelled document
   python -m eval.evaluate --from-db    # score what the pipeline already stored
   ```

Lines whose `gold` is still `null` are skipped, so you can score while labelling.
