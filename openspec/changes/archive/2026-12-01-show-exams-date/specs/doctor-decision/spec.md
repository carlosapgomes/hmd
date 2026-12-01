# Spec Delta

## ADDED Requirements

### Requirement: Exibição de exames com datas ordenados na estrutura extraída

A seção **Exames** de `build_structure_sections` (`apps/cases/presentation.py`, compartilhada entre detalhe médico e painel) SHALL exibir `exames_realizados` ordenados **com os mais recentes primeiro**, descartando entradas de ausência. Cada linha SHALL trazer nome, resultado e `(data: DD/MM/AAAA)` (ou `DD/MM/AAAA HH:MM`); itens sem data válida SHALL ficar ao final com `(sem data no laudo)`. Sem `exames_realizados`, SHALL manter fallback para `structured["exames"]`.

#### Scenario: Detalhe médico exibe exames ordenados dos mais recentes para os mais antigos com data formatada

- **GIVEN** um caso com `structured_data["exames_realizados"]` contendo exames em `2026-11-10`, `2026-11-28T08:30:00` e `2026-11-20`
- **WHEN** o contexto do detalhe médico é montado
- **THEN** a seção **Exames** exibe as linhas na ordem `28/11/2026 08:30`, `20/11/2026` e `10/11/2026`, cada uma com `(data: ...)`

#### Scenario: Exame sem data ou com data inválida aparece ao final com indicação explícita

- **GIVEN** um caso com um exame datado (`2026-11-25`) e outro sem data (`exam_datetime_iso=None`) ou com string não-ISO
- **WHEN** a seção **Exames** é construída
- **THEN** o exame datado aparece primeiro com `(data: 25/11/2026)` e o exame sem data válida aparece ao final com `(sem data no laudo)`, sem erro

#### Scenario: Entradas de ausência de exame são omitidas da seção Exames

- **GIVEN** `exames_realizados` contendo um exame válido e outro com `result_value="Sem exame"`
- **WHEN** a seção **Exames** é construída
- **THEN** apenas o exame válido é exibido

#### Scenario: Caso histórico sem exames_realizados usa fallback para exames

- **GIVEN** um caso antigo cujo `structured_data` possui apenas `exames` (7 chaves da policy) sem `exames_realizados`
- **WHEN** o detalhe médico é renderizado
- **THEN** a seção **Exames** exibe normalmente os exames de `structured_data["exames"]` como antes

#### Scenario: Paridade entre detalhe médico e painel de auditoria

- **GIVEN** um caso com `exames_realizados` preenchido
- **WHEN** os contextos do detalhe médico (`apps.doctor.presenters`) e do card de sumário do painel (`apps.dashboard.presenters`) são montados
- **THEN** ambos produzem exatamente as mesmas linhas ordenadas na seção **Exames**
