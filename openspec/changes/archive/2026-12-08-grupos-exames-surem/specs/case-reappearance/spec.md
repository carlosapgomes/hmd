# Spec Delta

## MODIFIED Requirements

### Requirement: Identidade explicável do mesmo pedido

O sistema SHALL exigir nome normalizado e conjunto efetivo de procedimentos iguais, mais regulação, CNS válido do paciente ou origem iguais e não vazios. Regulação/CNS dão evidência forte; origem exige conferência. Conflitos e múltiplos candidatos plausíveis impedem automação. Casos cujo conjunto efetivo de procedimentos contenha `nao_catalogado` SHALL ser excluídos do casamento automático de reapresentação e de prior-case, permanecendo independentes.

#### Scenario: Nova regulação com CNS igual
- **WHEN** chega pedido recente com nome e procedimento iguais e CNS válido igual ao caso na fila, mas regulação diferente
- **THEN** o par é candidato forte, sem exigir igualdade da regulação

#### Scenario: Mesmo paciente com procedimento diferente
- **WHEN** os identificadores coincidem mas o conjunto efetivo dos procedimentos difere
- **THEN** os pedidos permanecem independentes, sem encerramento por reapresentação

#### Scenario: Nome e origem sem identificador forte
- **WHEN** nome, procedimento e origem coincidem sem CNS ou regulação iguais
- **THEN** o sistema solicita conferência NIR, nunca encerra automaticamente

#### Scenario: Vazio e homônimo não comprovam identidade
- **WHEN** apenas nome coincide e as demais evidências estão vazias ou diferentes
- **THEN** não é criada resolução automática

#### Scenario: CNS conflitante ou múltiplos candidatos
- **WHEN** regulação coincide mas CNS válidos divergem, ou existem múltiplos candidatos ativos plausíveis
- **THEN** nenhuma seleção/encerramento automático ocorre e a ambiguidade é apresentada à conferência

#### Scenario: Procedimentos não catalogados não casam automaticamente

- **GIVEN** dois casos do mesmo paciente (mesmo nome e CNS válido) ambos resolvidos como `nao_catalogado`
- **WHEN** a verificação de reapresentação ou lookup de prior-case executa
- **THEN** os pedidos permanecem independentes, sem vínculo nem encerramento automático

#### Scenario: Nova regulação com CNS igual para procedimento catalogado

- **WHEN** chega pedido recente com nome e procedimento catalogado iguais e CNS válido igual ao caso na fila, mas regulação diferente
- **THEN** o par é candidato forte, sem exigir igualdade da regulação