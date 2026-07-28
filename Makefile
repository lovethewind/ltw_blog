format:
	uv run autoflake --in-place .
	uv run isort .
	uv run black .

check:
	uv run isort . --check-only
	uv run black . --check

db-revision:
	@test -n "$(message)" || (echo '请使用 message="迁移说明" 指定迁移名称' && exit 1)
	uv run alembic -c apps/db/alembic.ini revision --autogenerate -m "$(message)"

db-check:
	uv run alembic -c apps/db/alembic.ini check

db-upgrade:
	uv run alembic -c apps/db/alembic.ini upgrade head

db-current:
	uv run alembic -c apps/db/alembic.ini current

db-history:
	uv run alembic -c apps/db/alembic.ini history --verbose

db-sql:
	uv run alembic -c apps/db/alembic.ini upgrade head --sql
