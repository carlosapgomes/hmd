# Spec Delta

## MODIFIED Requirements

### Requirement: Verificação de paciente anonimizada

O texto extraído do anexo SHALL ser anonimizado antes de qualquer chamada LLM, no mesmo espaço determinístico de tokens do caso; a verificação por LLM SHALL usar o cliente e a resolução de modelo de estágio 1 do provedor ativo (`openrouter` ou `gemini`), executando **sempre** em tier `standard` mesmo quando `GEMINI_SERVICE_TIER="flex"` (para não reter o `worker-attachments`), receber apenas tokens (texto anonimizado do anexo e o pseudônimo do paciente do caso) e produzir `match`, `mismatch` ou `unknown` com resumo e evidência, persistidos na row do anexo e em evento. Falha da verificação SHALL marcar o anexo como falho sem efeito sobre o caso.

#### Scenario: Verificação retorna resultado persistido

- **GIVEN** um anexo com texto extraído do mesmo paciente do caso
- **WHEN** a verificação roda
- **THEN** o resultado é `match` com resumo e evidência, persistidos na row e em evento de anexo processado

#### Scenario: LLM de verificação só vê tokens

- **GIVEN** um anexo com dados reais de paciente no texto extraído
- **WHEN** a chamada de verificação é montada
- **THEN** o conteúdo enviado contém exclusivamente tokens — nenhum nome, documento ou data real presente nos mapas do anexo/caso

#### Scenario: Verificação usa o provedor ativo Gemini

- **GIVEN** `LLM_PROVIDER=gemini` e `GEMINI_MODEL` configurado (sem `LLM1_MODEL`)
- **WHEN** a verificação do anexo roda
- **THEN** ela usa o cliente Gemini e resolve o modelo do estágio 1 para `GEMINI_MODEL`

#### Scenario: Verificação força tier standard mesmo com GEMINI_SERVICE_TIER=flex

- **GIVEN** `LLM_PROVIDER=gemini` e `GEMINI_SERVICE_TIER="flex"`
- **WHEN** a verificação do anexo solicita o cliente LLM
- **THEN** ela aplica override para `service_tier="standard"` e `timeout_seconds=GEMINI_STANDARD_TIMEOUT_SECONDS`

#### Scenario: Falha de verificação é registrada

- **GIVEN** um anexo cuja chamada LLM de verificação falha
- **WHEN** o processamento roda
- **THEN** o anexo fica com status de falha e motivo em evento, e o caso segue normalmente
