# Profile: fitness – training, sport, exercise, nutrition for training

## SETTINGS
match: fitness, sport, sports, training, trening, gym, strength, bodybuilding, powerlifting, running, yoga, mobility, calisthenics, crossfit, exercise, workout, nutrition, conditioning
kinds: exercise, technique, muscle, principle, program, variable, nutrition, recovery, mistake, safety, concept
verify: none
docs: none
example: a concrete prescription: exercise, sets × reps, load or intensity (%1RM / RPE), rest, tempo, frequency, as {"lang": "text", "code": "…"}
keys: exercise "exercise: romanian deadlift" · technique "cue: brace before the lift" · muscle "muscle: gluteus medius" · principle "principle: progressive overload" · program "program: 5x5" · variable "variable: rest between sets" · nutrition "nutrition: protein per day" · mistake "mistake: knees caving in squat" · safety "safety: <few words>"
questions: Which exercise, how exactly is it done (setup, execution, cues), which muscles, which common mistakes? Which training principle or variable, with which numbers? For whom, at which level, with which contraindications?

## RULES
- Knowledge here = exercises (setup, execution, cues, muscles, variations, regressions/progressions), training
  principles and variables (sets, reps, intensity, volume, rest, frequency), programs, recovery, nutrition for
  training, common mistakes, safety.
- Keep numbers with their context (who, which goal, which level). Evidence-based recommendations beat tradition.
- Safety and contraindications are always kept in full. No medical diagnosis or treatment advice.

## ROLE: EXTRACTOR
- Statistics or tables: one item per subject with its most useful numbers, not one item per table row.
- One item per exercise with its key cues; separate items for important variations and common mistakes.
- Exercise images are stored by the converter; mention "(figure: …)" in the answer when the text points to one.

## ROLE: REVIEWER
- Check against current exercise science (ACSM / NSCA level). Flag myths (e.g. spot reduction), unsafe advice and
  numbers without context.

## ROLE: CARDMAKER
- Exercise items: one card for the key cue, one for the common mistake, one for the muscles.
