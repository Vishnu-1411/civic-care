"""Transparent AI-assisted complaint classification and duplicate scoring."""
import re
from difflib import SequenceMatcher

CATEGORY_RULES = {
    "Road Damage": ["pothole", "road", "crack", "broken road", "damaged road", "asphalt"],
    "Garbage": ["garbage", "trash", "waste", "rubbish", "dump", "litter"],
    "Water Leakage": ["water leak", "leakage", "pipe burst", "dripping", "water pipe"],
    "Streetlight": ["streetlight", "street light", "lamp", "light not working", "dark road"],
    "Drainage": ["drain", "sewage", "manhole", "blocked water", "overflow", "stagnant water"],
    "Public Property": ["bench", "park", "bus stop", "vandal", "broken fence", "public toilet"],
}
HIGH_RISK = ["accident", "dangerous", "open manhole", "electric wire", "electrical wire", "fire", "injury", "school", "hospital", "heavy traffic", "road collapse"]
MEDIUM_RISK = ["leak", "overflow", "blocked", "large", "deep", "smell", "mosquito"]


def analyze_complaint(text):
    clean = re.sub(r"\s+", " ", (text or "").lower())
    scores = {category: sum(1 for word in words if word in clean) for category, words in CATEGORY_RULES.items()}
    category = max(scores, key=scores.get)
    if scores[category] == 0:
        category = "General Public Issue"
    high = [word for word in HIGH_RISK if word in clean]
    medium = [word for word in MEDIUM_RISK if word in clean]
    if high:
        priority, reason = "High", "High-risk terms detected: " + ", ".join(high[:3])
    elif medium:
        priority, reason = "Medium", "Severity indicators detected: " + ", ".join(medium[:3])
    else:
        priority, reason = "Low", "No configured high-risk indicators found; administrator should verify."
    return {"category": category, "priority": priority, "reason": reason}


def text_similarity(text_a, text_b):
    """Combine token overlap and sequence similarity into a 0..1 score."""
    a = re.findall(r"[a-z]{3,}", (text_a or "").lower())
    b = re.findall(r"[a-z]{3,}", (text_b or "").lower())
    set_a, set_b = set(a), set(b)
    token_score = len(set_a & set_b) / max(1, len(set_a | set_b))
    sequence_score = SequenceMatcher(None, " ".join(a), " ".join(b)).ratio()
    return round(0.65 * token_score + 0.35 * sequence_score, 3)
