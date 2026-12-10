# Dataset Audit & ML Guide (`csi_dataset.csv`)

## 1. Empirical Audit of `csi_dataset.csv`

Direct inspection of all `1,500` rows (`1,501` lines including header) in `csi_dataset.csv` shows:

- **Columns:** `mean`, `std`, `median`, `max`, `min`, `label`
- **Row integrity:** `0` malformed rows, `0` `NaN`/`Inf` values, `0` exact duplicate rows, `0` cross-class conflicting feature vectors.
- **Class balance:** Exactly `500` rows each for `label = 0`, `label = 1`, `label = 2`, stored in three contiguous 500-row blocks (`rows 2–501`, `502–1001`, `1002–1501`).

### Critical Technical Findings

| Issue | Observed Evidence | Impact on ML |
| --- | --- | --- |
| **`min` column is constant `0.0`** | `min = 0.0`, `max = 0.0`, `std = 0.0` across all 1,500 rows | Null/guard subcarriers `(0, 0)` were not filtered before feature extraction; `min` has zero predictive information and `mean`/`std`/`median` are biased downward |
| **Heavy class overlap on single-packet features** | Class `0` mean `22.54±4.34`; Class `1` mean `20.94±4.63`; Class `2` mean `21.54±3.80` | Individual packets alone do not separate states cleanly; temporal window features (e.g., rolling variance over 1–2 seconds) are missing |
| **Missing provenance & metadata** | No `timestamp`, `session_id`, `node_id`, `rssi`, `channel`, or documented label definitions (`0`/`1`/`2`) | Ground truth is unverified; random 80/20 splits risk **temporal autocorrelation leakage** because each class is one contiguous 500-row block |

> **Conclusion:** `csi_dataset.csv` is useful as a small legacy sample for exploratory analysis, **not** sufficient on its own to train or claim a generalizable indoor human-sensing classifier.

---

## 2. Requirements for Reliable ML Collection (`record_csi_dataset.py`)

Use `record_csi_dataset.py` to collect a rigorous replacement dataset:

1. **Record multiple independent sessions** per label across different days, times, and subjects (`session_id` is logged automatically).
2. **Preserve RF & temporal features:** `record_csi_dataset.py` saves `timestamp`, `session_id`, `node_id`, `device_timestamp`, `rssi`, `noise_floor`, `channel`, `valid_subcarriers`, `amp_mean`, `amp_std`, `amp_median`, `amp_iqr`, `amp_max`, `amp_min_nonzero`, `phase_std`, `temporal_std`, and `label`.
3. **Prevent data leakage when evaluating:** Always use `GroupKFold` / `StratifiedGroupKFold` grouped by `session_id` (never randomly shuffle adjacent packets from the same recording into both train and test sets).
