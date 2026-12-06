
from pathlib import Path
import sys
import joblib
import pandas as pd

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix
)
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline

BASE_DIR = Path(__file__).resolve().parent
DATA_PATH = BASE_DIR / "data" / "WELFake_Dataset.csv"
MODEL_DIR = BASE_DIR / "models"

print("Loading dataset...")

if not DATA_PATH.exists():
    print("Dataset not found! Check your data folder.")
    sys.exit(1)

df = pd.read_csv(DATA_PATH)
df.columns = df.columns.str.strip().str.lower()

if not {"label", "title", "text"}.issubset(df.columns):
    print("Dataset must contain title, text and label columns.")
    print("Found:", list(df.columns))
    sys.exit(1)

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

print("Articles:", len(df))
print("Labels: 0 = Fake, 1 = Real")

X_train, X_test, y_train, y_test = train_test_split(
    df["news"],
    df["label"],
    test_size=0.20,
    random_state=42,
    stratify=df["label"]
)

print("Training model...")

model = Pipeline([
    ("tfidf", TfidfVectorizer(
        stop_words="english",
        max_features=100000,
        ngram_range=(1, 2),
        min_df=2,
        dtype="float32"
    )),
    ("classifier", LogisticRegression(
        max_iter=1000,
        solver="liblinear",
        random_state=42
    ))
])

model.fit(X_train, y_train)

print("\nTesting model...")

predictions = model.predict(X_test)

print("\nAccuracy:", round(
    accuracy_score(y_test, predictions) * 100, 2
), "%")

print("\nClassification Report:")
print(classification_report(
    y_test,
    predictions,
    target_names=["Fake", "Real"]
))

print("Confusion Matrix:")
print(confusion_matrix(y_test, predictions))

MODEL_DIR.mkdir(exist_ok=True)

joblib.dump(
    model,
    MODEL_DIR / "fake_news_pipeline.joblib",
    compress=3
)

print("\nSUCCESS! Model trained and saved.")
