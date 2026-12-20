"""
plate_matching.py
-----------------
Small helpers for comparing plate readings and combining several imperfect
readings of the same plate into one best guess.

WHY THIS IS NEEDED
OCR misreads look-alike characters (Y/X/I, 0/O, 8/B, 5/S...). While a car
is in view it is read many times, and each reading can be slightly
different, e.g.  GUY9878, GUX9878, GUI9878, CUX9878.
Instead of saving each variant, process_video.py collects all readings of
one car (a "track") and uses consensus() below to vote on the answer.
"""

from collections import defaultdict


def edit_distance(a: str, b: str) -> int:
    """How many single-character changes turn a into b.

    A "change" is replacing, adding or removing one character
    (this is called the Levenshtein distance). Examples:
        GUY9878 -> GUX9878  = 1  (Y replaced by X)
        KIU5084 -> IU5084   = 1  (K removed)
        KIU5084 -> ABC1234  = 7  (completely different)
    """
    # Classic dynamic-programming method: build the answer one row at a time.
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        for j, cb in enumerate(b, start=1):
            current.append(min(
                previous[j] + 1,                # remove a character
                current[j - 1] + 1,             # add a character
                previous[j - 1] + (ca != cb),   # replace (free if same)
            ))
        previous = current
    return previous[-1]


def longest_common_run(a: str, b: str) -> int:
    """Length of the longest run of characters that appears in both.

    "64724" and "KYC64721" share "6472", so this returns 4. Used to link a
    partial reading (half the plate cut off) to the full one.
    """
    best = 0
    for i in range(len(a)):
        for j in range(len(b)):
            k = 0
            while i + k < len(a) and j + k < len(b) and a[i + k] == b[j + k]:
                k += 1
            best = max(best, k)
    return best


def consensus(readings: list) -> str:
    """Vote on the most likely plate from a list of (text, confidence) pairs.

    Step 1: pick the most likely LENGTH (readings of the full plate usually
            agree on length; partial readings are shorter).
    Step 2: among readings of that length, vote on each character position
            separately, with each vote weighted by the reading's confidence.

    Voting per character works better than voting on whole readings:
        G U Y 9 8 7 8   (0.79)
        G U X 9 8 7 8   (0.79)
        C U X 9 9 7 8   (0.50)
        G U Y 9 8 7 8   (0.75)
        G U I 9 8 7 8   (0.41)
        -------------
        G U Y 9 8 7 8   <- each column's weighted winner
    """
    if not readings:
        return ""

    # Step 1: total confidence for each length.
    length_score = defaultdict(float)
    for text, conf in readings:
        length_score[len(text)] += conf
    best_length = max(length_score, key=length_score.get)

    # Step 2: weighted vote for each character position.
    same_length = [(t, c) for t, c in readings if len(t) == best_length]
    result = []
    for position in range(best_length):
        votes = defaultdict(float)
        for text, conf in same_length:
            votes[text[position]] += conf
        result.append(max(votes, key=votes.get))
    return "".join(result)
