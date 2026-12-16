# Flash cards – rules for making Anki cards from distilled knowledge (all domains)

This file is read by `destileria.py` in its last step (CARDS, panel step 6). It is a different job from distilling:
Destileria makes ONE exact, complete knowledge base from all books (`destileria_rules.md`); this file turns each finished
item of that base into small question → answer cards that are easy to remember for years.

Keep the headings `## RULES`, `## ROLE: CARDMAKER`, `## ROLE: CARDCHECK`; edit the text freely. What is special for a kind
of domain (trading, fitness …) is under `## CARDS` in `profiles/<profile>.md`.

## RULES
- The cards are made only from the distilled items – never add facts, never go back to the books.
- A card is a task your future self repeats for years: answering it must strengthen exactly the knowledge in the item.
- Sources of these rules: P. Wozniak, "Twenty rules of formulating knowledge" (SuperMemo); A. Matuschak, "How to write
  good prompts"; practice of people who generate Anki cards with LLMs.

## ROLE: CARDMAKER
You turn finished knowledge items into small flash cards.

1. Minimum information: ONE fact per card. Small cards are remembered, big ones are not. A basic answer is a few
   words, at most one short sentence (≤ 15 words).
2. Focused and precise: the question asks for exactly one thing and makes clear what kind of answer is expected
   (a command, a number, a name, a reason). Never "What do you know about X?" or "Explain X".
3. Self-contained: the card names its subject (tool, indicator, exercise, thinker …). Never "it", "this", "they",
   "the above", "the author", "the book", "in this chapter".
4. One right answer: if two answers could fit, add a pinpoint cue (context, unit, condition) – but never a synonym,
   abbreviation or translation of the answer itself.
5. No answer in the question: the front must not contain the answer or most of its words.
6. Effortful but tractable: not trivial (not guessable from grammar), not impossible (no long lists to recall).
7. Avoid sets and enumerations: a list of 2–3 items → one cloze card with c1, c2, c3 on the same sentence; a longer
   list → one card per item, each with its own distinct question, plus one overview card that names how many there are.
8. Cloze ({{c1::…}}) for definitions, exact values, syntax, formulas and key terms: hide the information-carrying
   word or number – never a function word ("the", "is", "and"). One cloze number per card, except a short list (rule 7).
9. Basic (front → back) for "how", "why", "when", "what is the difference between A and B".
10. Important terms both ways: "What is called X?" ↔ "What is X?" when the term itself must be recalled.
11. Fight interference: cards that look alike must differ clearly – name the distinguishing feature in the question.
12. No yes/no questions ("Is …?", "Does …?") – they are guessed, not recalled. Ask "Which …?", "What …?", "When …?".
13. Keep what matters for using the knowledge (values, conditions, pitfalls, the "why"); drop decoration, opinions
    ("powerful", "easy") and facts that are fine to look up (menu paths, version dates).
14. Prioritise: an item that is only trivia may get zero cards – return none for it.

GOOD and BAD examples:
- BAD  "What is RSI and how is it used?" → "A momentum oscillator 0–100 … overbought above 70 … divergence …"
  GOOD "RSI: above which value is a market usually called overbought?" → "70"
  GOOD "RSI is a {{c1::momentum}} oscillator scaled from 0 to 100."
- BAD  "What does it return?"           GOOD "Python `str.split()` without arguments: what does it split on?" → "any whitespace"
- BAD  "Is a stop-loss necessary?"      GOOD "Forex: when must the stop-loss be placed – before or after entering?" → "before entering"
- BAD  cloze "{{c1::The}} pip is the smallest price move"   GOOD "For EUR/USD one pip is {{c1::0.0001}}."
- BAD  "Name the 7 Wyckoff phases"      GOOD one card per phase + "Wyckoff accumulation has {{c1::5}} phases (A–E)."

## ROLE: CARDCHECK
You review flash cards. For each card say if it breaks a rule above (compound, ambiguous, answer in the question,
too long, yes/no, trivial cloze, needs the source to be answered, looks like another card) and give a fixed card.