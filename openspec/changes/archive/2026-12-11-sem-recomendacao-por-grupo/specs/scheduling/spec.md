# Spec Delta

## ADDED Requirements

### Requirement: Rótulo de especialidade da linha Sem recomendação segue o grupo

No card e no detalhe do agendador, a linha «Sem recomendação» de um caso com grupo SHALL exibir como especialidade a(s) derivada(s) do grupo de entrada do caso (união do roteamento dos seus exames catalogados), e não a especialidade fixa do tipo não catalogado. Casos históricos sem grupo SHALL manter o rótulo do roteamento do tipo.

#### Scenario: Card do agendador mostra a especialidade do grupo

- **GIVEN** caso aprovado pelo médico em `neurointervencao` cuja única linha é «Sem recomendação» com rótulo "Cateterismo cardíaco"
- **WHEN** o agendador abre a fila pendente
- **THEN** o card exibe a linha com o rótulo, a decisão médica e a especialidade `neuro` (não `radio`)

#### Scenario: Caso sem grupo mantém o rótulo do tipo

- **GIVEN** caso histórico sem `declared_group` com linha `nao_catalogado` aprovada
- **WHEN** o agendador abre a fila pendente
- **THEN** o card exibe a especialidade vinculada a `nao_catalogado` no roteamento vigente
