# AGENTS.md

## 1. Stack e versões

- **Backend:** Python 3.13+, Django 5.2 LTS (SSR — sem API REST/SPA).
- **Banco:** PostgreSQL 17 (`psycopg` 3).
- **Frontend:** Templates Django, Bootstrap 5.3 (CDN), CSS em `static/css/`, JS vanilla (HTMX apenas onde já adotado em partials de fila) — sem framework JS.
- **Assíncrono:** `django-q2` (clusters `pdf`, `anonymization`, `llm`, `attachments`); FSM com `django-fsm-2`.
- **Autenticação:** AD/Kerberos (`minikerberos`) + admin local permanente (ADR-0004/0009). Sem e-mails transacionais (ADR-0003) e sem troca de senha no app (ADR-0011).
- **Qualidade:** `uv` · `ruff` (lint+format+`B`/`DJ`/`DTZ`/`TID`, linha 100, py313) · `mypy` (strict + `django-stubs`) · `import-linter` (fronteiras entre apps) · `pytest` + `pytest-django`.

Projeto-fonte de padrões (somente-leitura): `/projects/dev/ats-web`. Clonar **padrões**, nunca copiar código às cegas.

## 2. Comandos de validação (Quality Gate)

```bash
# Lint + formato
uv run ruff check . && uv run ruff format --check .

# Tipos e fronteiras arquiteturais
uv run mypy .
uv run lint-imports

# Migrations sem drift + Django check
uv run python manage.py makemigrations --check --dry-run
uv run python manage.py check --settings=config.settings.dev

# Testes (ajuste TEST_DB_PORT se o container de teste estiver em porta customizada, ex.: 55438)
uv run pytest

# Gate completo oficial
uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run lint-imports && uv run python manage.py makemigrations --check --dry-run && uv run pytest
```

## 3. Operação local

```bash
uv sync
uv run python manage.py runserver --settings=config.settings.dev
uv run pytest apps/pipeline/tests/test_reconciliation.py   # teste focado
```

- Settings em `config.settings.{base,dev,prod,test,verify}`; `prod.py` falha fechado sem segredos (`*_FILE` ou `DJANGO_SECRET_KEY`).
- Banco de teste isolado (`config.settings.test`) nunca toca o banco de dev. Após mudar migrations, rode `uv run pytest --create-db` uma vez.
- Verificação visual/E2E (fora do quality gate): harness `verify-hmd` (`.pi/skills/verify-hmd/`), usando `config.settings.verify` e banco `hmd_verify_*`.

## 4. Arquitetura e constraints

- **Monolito Django SSR**; sem DRF, sem SPA, sem framework JS.
- Boundaries explícitos por app em `apps/`; lógica de negócio em `services.py`, módulos de domínio ou `models.py` — nunca em views/templates.
- Multi-role com papel ativo único em sessão; guard de intranet para conjuntos exclusivamente restritos (`nir`, ADR-0002).
- **Privacidade/PHI:** anonimização determinística-first (`ANONYMIZATION_USE_NER=False` default) obrigatória e fail-closed antes de qualquer chamada externa (LLM/OCR). Nunca versionar nem colocar dados reais de pacientes em testes, fixtures, logs, screenshots ou relatórios.
- Policy clínica sempre **consultiva** (recomenda e explica, nunca bloqueia decisão médica).
- Determinismo temporal em testes: usar `timezone.localdate(<aware>)`, nunca `<aware>.date()` contra `timezone.localdate()`.

## 5. Política de testes e verification

- **TDD obrigatório** quando houver test seam determinístico: `RED -> GREEN -> REFACTOR`.
- Quando teste unitário RED for artificial (ex.: layout/interação visual), produzir failing-before reproduzível na superfície adequada (integração ou `verify-hmd`).
- Testes nascem tipados (`mypy` strict cobre `config/`, `apps/` e `tests/`).

## 6. Workflow OpenSpec e execução (`openspec-flow`)

- Fluxo da change: `propose -> design (obrigatório) -> slices verticais (openspec-vertical-change-writer) -> execução (openspec-change-loop ou openspec-slice-loop) -> revisão humana -> archive`.
- O protocolo determinístico de worker fresh, reviewer read-only, snapshots e quality gate pertence ao plugin `openspec-flow` — não duplique esse protocolo nos slices nem ative um segundo controller simultaneamente.
- O slice é o contrato: implementar a menor mudança correta dentro do expected blast radius; escalar (`BLOCKED_NEEDS_DECISION`) se surgir decisão não prevista em `design.md`/ADRs.
- Ao arquivar uma change, **atualizar `PROJECT_CONTEXT.md` editando o snapshot no lugar** apenas se arquitetura, invariantes ou estado operacional mudaram — nunca empilhar histórico cronológico.

## 7. Política de commit e publicação

- Commits atômicos por slice, em português (ex.: `feat(grupos): resolução por grupo (slice-001)`), criados apenas pelo controller após `ACCEPTED`.
- Workers e reviewers nunca atualizam `tasks.md`, fazem staging, commit, push, merge ou archive.
- Nunca commitar `temp/`, `tmp/verification/`, `.env`, `secrets/`, caches ou relatórios de slice.
- Nunca executar `git push`, `merge`, `archive` ou deploy sem autorização explícita.

## 8. Anti-patterns proibidos

- Copiar código do `ats-web` sem adaptar ao domínio HMD.
- Ampliar escopo do slice ou reescrever `Case.declared_group` silenciosamente fora do contrato aprovado.
- Acoplar regra de negócio em views/templates ou deixar `TODO`/`FIXME` sem plano.
- Introduzir rota, link ou formulário de troca de senha (ADR-0011).
- Reportar conclusão sem rodar o quality gate oficial.
