# Contributing to Sutra

Thank you for helping improve Sutra! Contributions of bug fixes, documentation, tests, and new desktop application lesson packs are welcome.

## Adding a New Lesson Pack

1. Create a JSON file in `lessons/` (for example `lessons/blender_basics_001.json`) following the schema in [lessons/ps_portrait_001.json](lessons/ps_portrait_001.json).
2. Include bilingual `en` and `hi` fields for `title`, `goal`, `instruction`, and any `known_mistakes`.
3. Define clear `required_keywords`, `known_mistakes` (with normalized `highlight` coordinates `0.0–1.0`), and `success_signal` for each step.
4. Run the test suite:
   ```powershell
   pytest tests -v
   ```

## Security & Privacy Rules

- Never commit `.env` files, API keys, raw screen recordings, or local SQLite databases.
- Keep app capture strictly scoped to the user-authorized window with in-memory processing by default.
