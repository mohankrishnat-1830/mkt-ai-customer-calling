"""Bounded, testable English/Kannada delay fact handling; not general NLP."""
import re

WORDS={"zero":0,"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10,"eleven":11,"twelve":12,"thirteen":13,"fourteen":14,"fifteen":15,"sixteen":16,"seventeen":17,"eighteen":18,"nineteen":19,"twenty":20,
"ಒಂದು":1,"ಎರಡು":2,"ಮೂರು":3,"ನಾಲ್ಕು":4,"ಐದು":5,"ಆರು":6,"ಏಳು":7,"ಎಂಟು":8,"ಒಂಬತ್ತು":9,"ಹತ್ತು":10}
NUM=r"(?:\d{1,3}|"+ "|".join(sorted(map(re.escape,WORDS),key=len,reverse=True))+r")"
# Kannada combining marks are not reliable word-boundary markers, use explicit spacing/punctuation.
MATCH=re.compile(r"(?P<n>"+NUM+r")\s*(?:days?|ದಿನ(?:ಗಳು|ಗಳ)?|ದಿವಸ(?:ಗಳು)?)\s*(?:late|delayed?|ತಡ(?:ವಾಗಿ|ವಾಗಿತ್ತು)?|ಲೇಟ್)",re.I)
NEG=re.compile(r"(?:\bnot\s+"+NUM+r"|"+NUM+r"\s*(?:ಅಲ್ಲ|ಇಲ್ಲ|ಬೇಡ)|\b(?:not|instead|actually|correction|I mean)\b|ತಪ್ಪು|ಅಲ್ಲ|correct)",re.I)
OPT_OUT=re.compile(r"(?:\b(?:do not|don't|dont|stop|no more|never)\s+(?:contact|call|message|email|text)(?:\s+me)?\b|ಸಂಪರ್ಕಿಸಬೇಡಿ|ಕರೆ ಮಾಡಬೇಡಿ|ಫೋನ್ ಮಾಡಬೇಡಿ|ಮೆಸೇಜ್ ಮಾಡಬೇಡಿ|contact\s*(?:ಮಾಡಬೇಡಿ|ಬೇಡ)|call\s*(?:ಮಾಡಬೇಡಿ|ಬೇಡ))",re.I)
HUMAN=re.compile(r"(?:\bhuman\b|\bcomplaint\b|\brefund\b|\bunsafe\b|\bnot happy\b|\b(?:talk|speak)\s+(?:to|with)\s+(?:a\s+)?(?:person|manager|agent)\b|ಮಾನವ|ಮ್ಯಾನೇಜರ್|ದೂರು|ಸಹಾಯ ಬೇಕು)",re.I)
def number(t):
    t=t.lower()
    try:return int(t)
    except ValueError:return WORDS.get(t)
def delay(value):
    if not isinstance(value,str):return None
    matches=list(MATCH.finditer(value))
    if len(matches)!=1:return None
    m=matches[0]
    # "not ten days late" alone is NOT a positive assertion.
    before=value[max(0,m.start()-8):m.start()]
    after=value[m.end():m.end()+10]
    if re.search(r"\bnot\s*$",before,re.I) or re.match(r"\s*(?:ಅಲ್ಲ|ಇಲ್ಲ)",after):return None
    n=number(m["n"])
    return n if n is not None and 0<=n<=365 else None
def normalize_answer(value):
    if not isinstance(value,str):return value
    n=delay(value)
    if n is None:return value
    # Canonical only when the answer itself is a terse delay assertion; preserve other notes.
    m=MATCH.search(value)
    remaining=(value[:m.start()]+value[m.end():]).strip(" ,.!-").lower()
    if remaining in {"","delivery","delivery was","delivery is","it was","it is","order was","it","ಡೆಲಿವರಿ","delivery ಆಗಿತ್ತು"}:
        return f"Delivery was {n} {'day' if n==1 else 'days'} late."
    return value
def update(answers,text,requested_id=None):
    """Return target, corrected value, days; ambiguity -> no mutation."""
    n=delay(text)
    if n is None:return None
    candidates=[k for k,v in answers.items() if delay(v) is not None]
    if requested_id is not None:
        if requested_id not in candidates:return None
        k=requested_id
    elif len(candidates)==1:k=candidates[0]
    else:return None
    old=answers[k]
    m=MATCH.search(old)
    # Replace only the old delay clause, preserving any unrelated issue text.
    corrected=old[:m.start()]+f"{n} {'day' if n==1 else 'days'} late"+old[m.end():]
    return k,normalize_answer(corrected),n
def structured(answers):
    result={}
    for k,v in answers.items():
        n=delay(v)
        if n is not None:result.setdefault("delivery_delays",[]).append({"question_id":k,"days":n})
    if len(result.get("delivery_delays",[]))==1:
        result["delivery_delay_days"]=result["delivery_delays"][0]["days"]
    return result
