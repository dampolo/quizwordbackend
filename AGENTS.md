# QuizWord backend

## Django migrations

- Create or edit migration files only when the user explicitly asks for migration files. This applies to `makemigrations` and manual edits.
- Apply or roll back migrations only when the user explicitly asks for that database operation. This applies to `migrate` and to all databases, including temporary test databases.
- If a model change needs a migration, tell the user which app needs one.
