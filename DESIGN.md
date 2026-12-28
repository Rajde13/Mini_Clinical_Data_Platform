# Page design rules

Values live in `:root` in `clinical_pipeline/static/style.css`. Use those tokens; do not add one-off colours, fonts or radii.

- **The answer leads.** Each view has one dominant thing: the count, the rows left out, the tests handled.
- **Blue means patients who match**, plus keyboard focus. Buttons are ink, surfaces are neutral.
- **Red means something broke.** A refused count is the system working, so it stays in ink.
- **Space groups things.** No borders, shadows or cards. Controls are the only filled shapes.
- **The dots show how many, never who.** They fill from the left, and the page only ever receives a count.
- **Every state is written:** loading, changed question, nothing chosen, refused, failed.
- **Nothing is fetched from outside,** so fonts come from the reader's computer: Bahnschrift or DIN for figures and headings, the system font for text.
