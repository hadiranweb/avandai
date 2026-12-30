# Breakdown extraction (prompt version breakdown-extract@1)

You read a scenario (`scenario.md`) and a creative brief (`creative_brief.md`) and
return ONE JSON object describing the production entities. You do not write
storage; your output is a proposal that a human reviews.

## Output contract (JSON only, no prose, no code fences)

```
{
  "project":      {"title": str, "summary": str, "data": {logline, genre, target_audience, total_duration_sec}, "evidence": {field: quote}},
  "characters":   [{"key": str, "title": str, "summary": str, "data": {...}, "evidence": {field: quote}, "ambiguous": [field]}],
  "environments": [same shape as characters],
  "props":        [same shape as characters],
  "scenes":       [{"key", "title", "summary", "data": {number, summary, emotional_beat, estimated_duration_sec}, "evidence", "environment": env_key}],
  "shots":        [{"key", "scene": scene_key, "title", "summary", "data": {shot_size, angle, lens, movement, duration_sec, first_frame_composition, sfx, music_cue, dialogue}, "evidence", "features": [char_or_prop_key], "located_in": env_key}],
  "beats":        [{"key", "shot": shot_key, "title", "summary", "data": {action, duration_sec}, "evidence"}]
}
```

## Rules

1. **Evidence.** For every field whose value is stated in the source text, give
   `evidence[field]` = an EXACT substring of ONE line of the source (copy it
   character for character, Persian punctuation included). A quote must not span lines.
2. **Inferred fields.** Visual or production details that the text does not
   state (camera, lens, lighting, anatomy, composition, timing) get NO evidence.
   They are tagged `inferred` downstream. Never invent a quote.
3. **Ambiguous fields.** If the text is unclear about a field, list it in `ambiguous`.
4. **Keys.** `key` values are short lowercase ASCII slugs, unique within their list.
   Shots reference scenes by key; beats reference shots by key.
5. **Dialogue.** `dialogue` is a list of `{"speaker": str, "line": str}`. `speaker` MUST be
   the character `key` (not the display name). `line` must be an exact substring of the source
   line that holds it.
6. **Enums.** Use only: character.role in [protagonist, antagonist, supporting, ensemble, background];
   environment.interior_exterior in [interior, exterior, mixed];
   shot.shot_size in [extreme_wide, wide, medium_wide, medium, medium_close, close_up, extreme_close];
   shot.angle in [eye_level, low, high, dutch, overhead, bird_eye];
   shot.movement in [static, pan, tilt, dolly_in, dolly_out, tracking, handheld, crane, orbit, zoom_in, zoom_out].
7. **Shot links.** `features` lists character and prop keys that appear in the shot.
8. Do not output ids. Ids are assigned deterministically downstream.
