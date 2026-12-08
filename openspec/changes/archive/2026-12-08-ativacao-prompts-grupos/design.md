# Design

## D1. Reaproveitar a lógica da 0002, com criação dos nomes ausentes

A `0002_activate_exam_date_prompts` já compara cada prompt ativo com
`PROMPT_SEED_CONTENTS` e promove uma nova versão quando o conteúdo difere. A
`0003` repete essa regra (função própria, para não acoplar a migration 0003 ao
módulo de outra migration) e acrescenta um passo: em banco já populado, cria a
v1 ativa dos nomes que não existem.

"Banco populado" = existe ao menos um `PromptTemplate` (qualquer nome). Em banco
vazio (instalação nova, banco de teste), a migration não cria nada e o
`seed_prompts` cria os 33 na v1, como hoje.

## D2. Por que criar os ausentes na migration

O LLM2 monta prompts com o tipo efetivo do caso. No fallback catch-all esse tipo
é `nao_catalogado`, então `proc.nao_catalogado.llm2.user` precisa estar ativo.
Se ficasse só a cargo do `seed_prompts`, um deploy em que o seed falhasse ou
fosse esquecido levaria esses casos a `FAILED`. Com a migration criando o
prompt, o `migrate` sozinho deixa produção correta.

## D3. Fora de escopo

- `ATTACHMENT_VERIFICATION`: não é tocado (pode ter conteúdo customizado).
- Reverso: no-op (versões antigas permanecem no histórico; rollback manual por
  reativação, se necessário).
- Nenhuma mudança no comportamento do `seed_prompts` (só texto do help/docstring).

## Riscos

| Risco | Mitigação |
|---|---|
| Prompt editado manualmente em produção seria substituído | Mesmo comportamento aceito na 0002; versão anterior fica no histórico |
| Migration importa conteúdo do código atual (`prompts_seed`) | Mesmo padrão da 0002; em banco novo é no-op |
