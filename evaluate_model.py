
from pathlib import Path
import json
import joblib
import pandas as pd

from sklearn.model_selection import train_test_split
from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    confusion_matrix
)

BASE_DIR = Path(__file__).resolve().parent

DATA_PATH = BASE_DIR / "data" / "WELFake_Dataset.csv"
MODEL_PATH = BASE_DIR / "models" / "fake_news_pipeline.joblib"
OUTPUT_PATH = BASE_DIR / "models" / "metrics.json"

print("Loading dataset and trained model...")

df = pd.read_csv(DATA_PATH)
df.columns = df.columns.str.strip().str.lower()

df["title"] = df["title"].fillna("")
df["text"] = df["text"].fillna("")
df["news"] = df["title"] + " " + df["text"]

df = df[["news", "label"]].dropna()
df["label"] = pd.to_numeric(df["label"], errors="coerce")
df = df.dropna()
df = df[df["label"].isin([0, 1])]
df = df[df["news"].str.strip().str.len() >= 20]
df = df.drop_duplicates(subset="news")
df["label"] = df["label"].astype(int)

X_train, X_test, y_train, y_test = train_test_split(
    df["news"],
    df["label"],
    test_size=0.20,
    random_state=42,
    stratify=df["label"]
)

print("Loading model...")
model = joblib.load(MODEL_PATH)

print("Evaluating model...")
predictions = model.predict(X_test)

accuracy = accuracy_score(y_test, predictions)
precision = precision_score(y_test, predictions, zero_division=0)
recall = recall_score(y_test, predictions, zero_division=0)
f1 = f1_score(y_test, predictions, zero_division=0)

matrix = confusion_matrix(y_test, predictions, labels=[0, 1])

results = {
    "accuracy": round(accuracy * 100, 2),
    "precision": round(precision * 100, 2),
    "recall": round(recall * 100, 2),
    "f1_score": round(f1 * 100, 2),
    "confusion_matrix": matrix.tolist(),
    "test_articles": int(len(y_test)),
    "label_order": ["Fake", "Real"]
}

OUTPUT_PATH.parent.mkdir(exist_ok=True)
OUTPUT_PATH.write_text(json.dumps(results, indent=4))

print("\n===== TRUTHLENS MODEL RESULTS =====")
print("Accuracy:", results["accuracy"], "%")
print("Precision:", results["precision"], "%")
print("Recall:", results["recall"], "%")
print("F1 Score:", results["f1_score"], "%")
print("Test articles:", results["test_articles"])
print("\nConfusion Matrix:")
print(matrix)
print("\nSUCCESS! Metrics saved to models/metrics.json")
