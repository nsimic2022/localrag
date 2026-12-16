# Destileria profiles

One file per kind of domain. Destileria picks the profile by the **folder name** of the domain
(`Documents\Forex` → `trading`, `Documents\Linux` → `tech` …) using the `match:` words below; if nothing matches it
uses `general`. You can force one: `py destileria.py --run Forex --profile trading` (it is remembered for that domain)
or choose it in the panel.

Each file has a `## SETTINGS` block, then the same headings as `destileria_rules.md` (`## RULES`,
`## ROLE: EXTRACTOR`, `## ROLE: REVIEWER` …) – added to the distilling rules for that role – and `## CARDS`,
added to the flash-card rules of `card_rules.md`.
Copy a file to make a new profile – the file name is the profile name.

| Setting | Meaning |
|---|---|
| `match` | folder-name words that select this profile (whole words; `forex` matches `Forex` and `Forex_2024`) |
| `kinds` | item kinds, in the order they appear on a page |
| `verify` | `docker` = run the examples in containers (bash / python) · `none` |
| `docs` | `help` = compare commands with their own `--help` · `none` |
| `example` | what a good example is in this domain (told to the extractor) |
| `keys` | how keys are written (merging the same item from many books depends on it) |
| `questions` | what the extractor asks itself while reading |
