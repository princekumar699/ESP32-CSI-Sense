# Dataset Documentation (`csi_dataset.csv`)

`csi_dataset.csv` contains pre-extracted Channel State Information (CSI) amplitude summary features stored in standard comma-separated format.

---

## Schema

- **Total Data Rows:** `1,500` (`1,501` lines including header)
- **File Size:** ~113.8 KB

| Column | Type | Description |
| --- | --- | --- |
| `mean` | `float` | Mean subcarrier amplitude for the CSI frame |
| `std` | `float` | Standard deviation of subcarrier amplitudes |
| `median` | `float` | Median subcarrier amplitude |
| `max` | `float` | Maximum subcarrier amplitude |
| `min` | `float` | Minimum subcarrier amplitude |
| `label` | `int` | Target class label (`0`, `1`, or `2`) |

### Class Layout in `csi_dataset.csv`

The rows are stored in three contiguous 500-row blocks:
- Lines `2–501` (`500` rows): `label = 0`
- Lines `502–1001` (`500` rows): `label = 1`
- Lines `1002–1501` (`500` rows): `label = 2`

> **Note:** Because the dataset is ordered by class label, always **shuffle** or use **stratified splits** (e.g., `train_test_split(..., stratify=y, random_state=42)`) before training or evaluating machine learning models.

---

## Quick Start in Python

### Standard Library (`csv`)

```python
import csv
from collections import Counter

with open("csi_dataset.csv", newline="", encoding="utf-8") as f:
    rows = list(csv.DictReader(f))

print("Total rows:", len(rows))
print("Class counts:", Counter(row["label"] for row in rows))
```

### Pandas & scikit-learn Example

```python
import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import classification_report

df = pd.read_csv("csi_dataset.csv")
X = df[["mean", "std", "median", "max", "min"]]
y = df["label"]

X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.2, stratify=y, random_state=42
)

clf = RandomForestClassifier(n_estimators=100, random_state=42)
clf.fit(X_train, y_train)
print(classification_report(y_test, clf.predict(X_test)))
```
