# AGENTS.md

## Project purpose
This repository collects and summarizes telecom intelligence related to 6G, 3GPP, RAN, O-RAN, Ericsson, Light Reading, and 6G Futures.

## Ground rules
- Keep source configuration in `config/sources.yml` whenever possible.
- Do not hard-code one-off parsing logic unless a source cannot be handled generically.
- Preserve the credibility labels:
  - A: official standard/spec/meeting report
  - B: vendor official blog/white paper
  - C: trade media
  - D: independent analyst/blog/newsletter
  - E: unverified interpretation
- Summaries must separate facts from opinions and unresolved claims.
- Do not present media/blog claims as formal 3GPP conclusions.

## Validation
After changes, run:

```bash
python src/collector.py collect
python src/collector.py enrich --limit 5
python src/collector.py weekly --days 7
```

If network access is unavailable, at least run static checks:

```bash
python -m py_compile src/collector.py
```

## Preferred change style
- Small, focused commits.
- Keep prompts in `prompts/`, source definitions in `config/`, and logic in `src/`.
- Update `README.md` when adding user-facing commands.
