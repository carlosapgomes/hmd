# Spec Delta

## MODIFIED Requirements

### Requirement: Extração híbrida com auditoria de OCR externo

O sistema SHALL extrair o texto de cada anexo de forma assíncrona após a anonimização do relatório principal: PDFs com camada de texto extraem localmente; fotos, scans e PDFs-imagem usam OCR externo por modelo de visão do provedor ativo (`openrouter` ou `gemini` via `LLM_PROVIDER`), com evento de auditoria registrado antes do envio externo. Falha de configuração (`VISION_MODEL` ou chave do provedor ativo ausente) SHALL falhar fechado antes do registro do evento de envio externo. Falha de extração SHALL marcar o anexo como falho com motivo, sem bloquear o andamento do caso.

#### Scenario: PDF com camada de texto extrai localmente

- **GIVEN** um anexo PDF com camada de texto pendente
- **WHEN** o processamento do caso roda
- **THEN** o texto é extraído localmente, o anexo fica processado com método local e nenhum evento de OCR externo é registrado

#### Scenario: Foto de laudo usa OCR externo com auditoria

- **GIVEN** um anexo JPEG pendente
- **WHEN** o processamento roda
- **THEN** a imagem é transcrita pelo modelo de visão do provedor ativo e um evento de auditoria do envio externo fica registrado na trilha do caso antes do envio

#### Scenario: Foto de laudo usa Gemini quando LLM_PROVIDER=gemini

- **GIVEN** `LLM_PROVIDER=gemini`, `VISION_MODEL` e `GEMINI_API_KEY` configurados, e um anexo JPEG pendente
- **WHEN** o processamento roda
- **THEN** a imagem é enviada ao modelo de visão Gemini (bytes + mime type) com o mesmo mapeamento de erros tipados e evento de auditoria registrado antes do envio

#### Scenario: Chave Gemini ausente falha fechado antes da auditoria de envio

- **GIVEN** `LLM_PROVIDER=gemini`, `VISION_MODEL` configurado e `GEMINI_API_KEY` vazia
- **WHEN** a extração de uma foto é acionada
- **THEN** o anexo falha com erro de autenticação antes de registrar o evento `CASE_ATTACHMENT_EXTERNAL_OCR_DISPATCHED`

#### Scenario: PDF-imagem usa OCR externo

- **GIVEN** um anexo PDF sem camada de texto (imagem digitalizada)
- **WHEN** o processamento roda
- **THEN** as páginas são transcritas pelo modelo de visão do provedor ativo e o evento de auditoria é registrado

#### Scenario: Falha de OCR externo não bloqueia o caso

- **GIVEN** um anexo cujo OCR externo falha
- **WHEN** o processamento roda
- **THEN** o anexo fica com status de falha e motivo registrado em evento, e o caso segue seu fluxo normalmente

### Requirement: Verificação de paciente anonimizada

O texto extraído do anexo SHALL ser anonimizado antes de qualquer chamada LLM, no mesmo espaço determinístico de tokens do caso; a verificação por LLM SHALL usar o cliente e a resolução de modelo de estágio 1 do provedor ativo (`openrouter` ou `gemini`), receber apenas tokens (texto anonimizado do anexo e o pseudônimo do paciente do caso) e produzir `match`, `mismatch` ou `unknown` com resumo e evidência, persistidos na row do anexo e em evento. Falha da verificação SHALL marcar o anexo como falho sem efeito sobre o caso.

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

#### Scenario: Falha de verificação é registrada

- **GIVEN** um anexo cuja chamada LLM de verificação falha
- **WHEN** o processamento roda
- **THEN** o anexo fica com status de falha e motivo em evento, e o caso segue normalmente
