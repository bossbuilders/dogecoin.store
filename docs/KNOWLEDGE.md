# Help articles and search (not connected yet)
`store/knowledge/` holds short public help articles and a search over them. It's the first step towards DogeAI answering
players from our own documents, with a model we run ourselves. Nothing calls it yet.

- Only the `.md` files in that folder are searched. The technical docs aren't, because they include server setup and security notes.
- Numbers an admin can change are written as `{setting}` and filled in when read. A closed feature answers "isn't open yet".
- The search needs no AI, no new package and no outside service. It returns nothing when no article fits.
- `tests/knowledge/questions.json` has 100 questions with proposed answers. `approved` stays false until the owner has approved
  them. They must never be used for training.
- `tests/knowledge/fresh.json` has 60 more questions, used only to measure the search. Don't tune articles to fit them.
- The first three results held the right article for 86 of 88 test questions the articles cover. For the fresh ones it was 44 of 50.
  The search matches words, so it misses questions phrased very differently ("The mug arrived smashed").
