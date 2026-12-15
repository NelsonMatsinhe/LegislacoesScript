# Recolha de legislação de Moçambique desde 2025

15 de Dezembro de 2026 · Fases 2 a 7 · Validação local

## Resultado e preservação

Passaram 95 testes em 8,25 segundos na última execução. Os manifestos SHA-256 anteriores e posteriores coincidiram para os mesmos 1.422 PDFs e para a base de dados original. O total físico inclui documentos fora da selecção e em revisão. O inventário inicial tinha 829 PDFs únicos confirmados desde 2025, dos quais 733 de 2025 e 96 de 2026. Não houve novas descargas externas, reorganização do acervo real, alteração de configuração de produção, publicação de código ou activação de serviços.

## Fase 2 · Arquitectura e migração

A [arquitectura](arquitectura-recolha.md) descreve a integração. O código usa Requests e BeautifulSoup. A recolha dispensa Selenium e perfis de navegador. A coluna opcional de página em instruments e o índice de eventos são aditivos. Os instrumentos anteriores mantêm a página vazia até nova extracção. O controlo operacional utiliza a base de pausas separada.

A migração foi ensaiada numa cópia. A verificação interna SQLite passou e a comparação dos campos anteriores preservou 5.801 publicações, 39 fontes registadas, 3.502 instrumentos, 5.849 origens, 3.667 eventos e 6 turnos. A segunda inicialização leu 42 entradas de configuração. O número de entradas configuradas difere do número de fontes já registadas na base. Há 31 entradas activas e 11 desactivadas. A consulta local não certifica disponibilidade remota.

## Fases 3 e 4 · Acesso e privacidade

- Limites e pausas por domínio, exclusão entre processos Linux, janela de pedidos, espera progressiva e respeito por Retry-After. O histórico operacional guarda 30 dias por domínio activo. As pausas e a posição da fila sobrevivem ao reinício.
- Uma recusa, autenticação exigida, CAPTCHA, desafio reconhecido ou certificado inválido suspende a origem para revisão. A retoma manual mantém o prazo de espera. As regras de robots.txt são verificadas por caminho. A recolha automática limita-se às fontes activas.
- Removeram-se a resolução automática de desafios e as opções de ignorar robots.txt ou desactivar a verificação TLS por serem incompatíveis com os requisitos aprovados.
- Sessões e cookies em memória por origem, sem aproveitar credenciais do navegador ou do ambiente. Registos com ocultação de dados, rotação e níveis configuráveis. Permissões privadas para novos ficheiros do processo e do instalador. Ficheiros e registos históricos conservam as permissões existentes.

## Fase 5 · Documentos

O limite inferior é 2025. A monitoria inclui os anos seguintes e a fila dá prioridade às séries II e III conhecidas. O cabeçalho confirma a classificação por ano, mês e série. O OCR integral complementa páginas com imagens e pouco texto. O comando de nova tentativa preserva o texto anterior se a leitura continuar incompleta. Um erro de classificação não basta para colocar o original em quarentena.

A comparação por hash distingue ficheiros e mantém origens. As referências repetidas no mesmo PDF são agrupadas por tipo, número e ano, com a primeira página detectada. Coincidências entre publicações ficam para revisão. O relatório de lacunas indica números ausentes até ao maior observado em cada série, sem concluir que existem edições em falta.

## Fase 6 · Validação

A execução usou pytest, pastas temporárias, servidores locais, respostas simuladas e PDFs gerados para os testes. A verificação de espaços em branco do Git passou.

| Grupo | Casos verificados |
| --- | --- |
| Acesso | Limites, pausas progressivas, 429 com Retry-After, 403, CAPTCHA, autenticação, desafio em 503, timeout, TLS inválido e falhas temporárias |
| Privacidade | Separação de sessões, limpeza de cookies, ocultação de credenciais e restrições no destino de redireccionamento |
| Documentos | SHA-256, PDF corrompido, OCR de imagem, primeira página, fila de revisão e preservação diante de falha de classificação |
| Continuidade | Reinício, persistência, concorrência em origens distintas, exclusão na mesma origem e limite de erros |
| Monitor | Dois ciclos com uma fonte suspensa e outra com edições de 2024, 2025 e 2026. Apenas 2025 e 2026 foram descarregadas, uma vez cada, para as pastas de Maio da série II |

## Fase 7 · Ficheiros e recomendações

Criados neste trabalho

- `scraper/control.py`, `scraper/privacy.py` e `tests/test_operacao.py`
- `docs/arquitectura-recolha.md` e `docs/relatorio-fases-2-7.md`

Actualizados neste trabalho

- `main.py`, `.env.example`, `install.sh` e `README.md`
- `scraper/http.py`, `scraper/diagnostics.py`, `scraper/db.py`, `scraper/pipeline.py`, `scraper/ocr.py` e `scraper/report.py`
- `scraper/sources/generic.py`, `scraper/sources/inm.py`, `scraper/sources/mozlex.py`, `scraper/sources/wordpress.py` e `tests/test_core.py`

As alterações já existentes em config/sources.json e scraper/metadata.py foram preservadas. Antes de colocar a nova versão em operação, parar monitores antigos, copiar as bases e rever permissões dos ficheiros históricos. Rever também incidentes antigos, pois as pausas antigas podem conter apenas a data de expiração. Consultar o [guia de operação](../README.md) para os comandos.

A disponibilidade dos portais, incluindo INM e MozLex, continua por validar em condições autorizadas. A cobertura depende da paginação, das regras de cada origem e da legibilidade dos PDFs. O OCR pode falhar e uma referência citada pode não corresponder a um diploma publicado nessa edição. Não foi efectuado reprocessamento integral do acervo.
