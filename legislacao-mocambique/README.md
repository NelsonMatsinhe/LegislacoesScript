# Legislação de Moçambique — recolha e arquivo

## Receber PDFs encontrados manualmente

Coloque os PDFs na pasta `data/entrada`, dentro do projecto. Também pode usar subpastas. A entrada aceita ficheiros `.pdf` e `.PDF`. Os originais ficam nessa pasta e a cópia organizada vai para o arquivo. O cabeçalho e o OCR determinam ano, mês, série e número, seguindo o padrão `2026/01 janeiro/series-ii/br-series-ii-20-01-2026-n.º-12--<hash>.pdf`.

Para verificar a pasta uma vez, execute

```bash
.venv/bin/python main.py inbox
```

Para continuar a verificar enquanto procura mais documentos, execute

```bash
./organizar-entrada.sh
```

O organizador verifica a entrada a cada 30 segundos. Pare com Ctrl+C e volte a executar para continuar. Ficheiros com alteração nos últimos cinco segundos aguardam o ciclo seguinte. Duplicados de conteúdo reutilizam o arquivo. Documentos sem confirmação suficiente ficam em revisão. Documentos anteriores a 2025 ficam fora da selecção e os originais são preservados. Versões diferentes continuam disponíveis, mesmo quando pertencem ao mesmo diploma.

O relatório por ficheiro está em `data/reports/entrada-manual.json`. Os estados `already_processed`, `waiting` e `error` indicam, respectivamente, conteúdo recebido antes, ficheiro recente ou em escrita e falha de leitura. Consulte `destination` para o destino. Uma leitura falhada é tentada de novo na próxima passagem. Use `--retry-review` para repetir também a classificação de conteúdo já recebido, por exemplo depois de instalar o modelo OCR.

Pode escolher outra pasta com `.venv/bin/python main.py inbox --folder /caminho/Downloads --watch`. Escolha uma pasta separada das pastas do arquivo. A recepção é local e não precisa de acesso ao portal de origem.

Aplicação Python para descobrir, descarregar, verificar, extrair texto e catalogar PDFs públicos. Inclui adaptadores INM, Banco de Moçambique, API pública da Autoridade Tributária e portais HTML/WordPress (PDF, SDM e WPDM).

## Executar

```bash
./install.sh
source .venv/bin/activate
python main.py sources
python main.py probe                         # diagnóstico das fontes activas
python main.py run --all-years --pages 5 --limit 100
python main.py verify
python main.py organize                      # simular sem alterar ficheiros/base
python main.py organize --apply              # aplicar ano, série e nomes
python main.py report
```

Para recolher apenas algumas fontes ou anos:

```bash
python main.py run --source bancomoc,at,inss --year 2026 --pages 10 --limit 50
python main.py scan --source bancomoc --years 2025,2026 --pages 30
python main.py download --source bancomoc --limit 100
python main.py extract --limit 100
```

`--pages` limita páginas por portal genérico e por categoria no Banco de Moçambique. INM pagina a listagem e consulta os detalhes encontrados. A AT lê uma árvore pública de documentos numa chamada. `--all-years` evita limitar a recolha ao ano corrente. O limite de download conta registos processados, incluindo reutilização de duplicados. A descoberta é limitada: uma execução não garante esgotar o arquivo histórico.

## Continuar de onde parou

Para continuar apenas as descargas já descobertas, execute `python main.py download --limit 100`. Pode limitar a uma fonte com `--source mozlex`. Use a mesma pasta de dados. O programa guarda o documento antes do pedido e retoma esse PDF desde o início se a transferência for interrompida. Os PDFs já catalogados com ficheiro local ficam fora da fila. Na primeira actualização, a fila aproveita o próximo registo guardado pela versão anterior, quando disponível.

Em `run` e `monitor`, a pesquisa de uma fonte com descarga interrompida fica adiada nesse ciclo para dar prioridade à retoma. As outras fontes continuam. Em `health`, consulte `retomar_ids`. A retoma respeita o tempo de espera e as suspensões manuais.

No MozLex, a pesquisa guarda também o ano e a página antes de cada pedido. Repita a pesquisa com os mesmos filtros de ano e série. Uma pesquisa concluída volta a verificar as primeiras páginas no ciclo seguinte para encontrar novidades. Nos restantes portais a retoma é por documento e a pesquisa pode revisitar listagens.

## Acesso e recuperação

A recolha e a monitoria começam em **2025**. As opções antigas para ignorar robots.txt ou desligar a verificação dos certificados deixaram de ter efeito. Cada destino de redireccionamento é verificado. Só as fontes automáticas activas entram na pesquisa e na fila de descarga.

```bash
python main.py health
python main.py download --retry-errors --limit 50
python main.py extract --retry-ocr --limit 50
```

O comando `health` consulta o estado local sem contactar os portais. O campo `held` identifica suspensões que exigem intervenção. O campo `remaining` indica segundos de espera. Após resolver a causa e confirmar autorização para a recolha, use `python main.py resume --source ID --authorized`, substituindo ID pelo identificador da fonte. A retoma mantém as pausas temporais em vigor.

Para saltar origens em pausa e continuar apenas com as disponíveis, sem as reactivar nem aguardar:

```bash
python main.py download --skip-paused --limit 100
python main.py run --skip-paused --source inm,bancomoc,at,ts-legislacao --limit 100
```

A origem bloqueada mantém a fila e a pausa; os documentos ficam para o próximo ciclo. Quando a pausa expira, a origem volta automaticamente à rotação sem precisar de `resume` (que é apenas para suspensões manuais/`held`).

Para excluir uma origem do ciclo sem alterar a configuração:

```bash
python main.py download --exclude-source mozlex --limit 100
```

O campo opcional `priority` em `config/sources.json` define a ordem dos portais na fila de downloads (números menos elevados primeiro; omissão = 100). A ordem interna por turno é mantida dentro de cada prioridade.

O comando `verify` identifica anomalias. Só use `verify --repair` após cópia de segurança. A reparação preserva PDFs ilegíveis em quarentena e recoloca ausências na fila. Uma divergência de hash ou um erro ao classificar o cabeçalho requer revisão.

## Organização e nomes

```text
data/
  raw/2025/06 junho/series-i/br-series-i-05-06-2025-n.º-110--<hash>.pdf
  raw/2026/10 outubro/series-ii/...
  raw/2026/10 outubro/series-iii/...
  review/raw/SEM_ANO/SEM_MES/SEM_SERIE/...
  text/<ano>/<mes>/<serie>/<mesmo_nome>.txt
  database/legislacao.sqlite3
  reports/catalogo.csv
  reports/portais.json
  reports/latest.md
  logs/recolha.log
```

O padrão é `br-series-i-DD-MM-AAAA-n.º-N--<hash>.pdf`. O hash distingue versões e suplementos diferentes sem sobrescrever ficheiros. O título, URL, fonte, número, data, hash completo e caminhos ficam no catálogo CSV e na base SQLite. As categorias “Leis”, “Avisos” ou “Circulares” não são séries do Boletim: ficam em `SEM_SERIE` quando o cabeçalho não comprova I, II ou III.

O cabeçalho do PDF confirma ano, série e número por texto ou OCR. O título/nome do ficheiro é apenas uma pista de descoberta. Sem confirmação no conteúdo, o PDF fica em `review/raw/SEM_ANO`; aguarda revisão. Documentos antigos já classificados pelo script anterior podem ser corrigidos com `organize --apply`.

Ficheiros com o mesmo SHA-256 partilham um PDF físico e mantêm as várias origens no catálogo. A importação manual verifica o cabeçalho e copia documentos elegíveis para o arquivo, preservando o original:

```bash
python main.py import-pdf ~/Downloads/boletins --year 2026
```

`--year` da importação regista uma indicação; só o conteúdo do PDF confirma o ano para entrar no arquivo seleccionado. Há OCR automático do cabeçalho para confirmar metadados; PDFs sem texto integral legível continuam marcados `needs_ocr`. Os instrumentos detectados incluem referências citadas no texto; o catálogo de instrumentos não comprova que cada referência seja um diploma publicado nesse PDF nem determina vigência.

## Configuração

Ver `.env.example`. Os valores globais de intervalo e espera podem ser ajustados por origem no objecto opcional `policy` da fonte. Por exemplo, `{"interval":5,"requests":20,"window":60,"timeout":45,"cache_seconds":120}` permite 20 pedidos por minuto com cinco segundos de intervalo mínimo. Os tempos são em segundos. `REQUEST_JITTER` apenas acrescenta tempo aos intervalos e pausas locais. O prazo indicado pelo portal é respeitado. As regras mais restritivas de robots.txt continuam em vigor. Cada domínio admite um pedido de cada vez. O limite de tamanho é `MAX_DOWNLOAD_BYTES`.

As sessões são isoladas por origem e descartadas após cada ciclo. Apenas páginas públicas pequenas, sem cookies ou restrições de cache, são reutilizadas em memória. Para transporte privado existe `TRANSPORT_PROXY` fixo. Não inclua segredos no repositório. Use uma conta Linux sem privilégios. Os novos ficheiros são privados e o registo `recolha.log` roda aos 5 MiB com cinco cópias. Ajuste `LOG_LEVEL` para controlar o detalhe.

```bash
python main.py monitor --once --pages 5
python main.py monitor --interval 21600 --pages 5
```

A monitoria inclui 2025 e todos os anos posteriores por omissão.

O relatório `lacunas-series.json` indica números por localizar até ao maior número observado em cada série. Não comprova que todas as edições tenham sido publicadas ou que cada PDF seja uma edição integral. O OCR de texto (`PDF_TEXT_OCR=1`) processa páginas digitalizadas com pouco texto. A primeira página de cada referência fica na tabela `instruments` quando detectada em nova extracção.

## Testes

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

Os testes locais cobrem descargas, duplicados entre execuções, falsas respostas PDF, metadados, anos de upload, SDM/WPDM, API AT, robots, limite de tamanho, integridade e reorganização sem efeitos na simulação. Os resultados reais deste ambiente estão em `data/reports/validacao.md` e `data/reports/portais.json`. Portais em manutenção ou com desafio de segurança não são apresentados como funcionais.

## Recolha desde 2025 e confirmação do ano no PDF

A configuração actual usa `MIN_YEAR=2025`. A fila de downloads e as novas tentativas excluem anos anteriores conhecidos. `--all-years` significa agora todos os anos **dentro deste limite**, incluindo anos futuros; não recupera o histórico anterior a 2025. Para acompanhar 2025 e os anos seguintes:

```bash
python main.py setup-ocr
python main.py run --all-years --pages 10 --limit 100
python main.py organize --apply
python main.py verify
python main.py report
```

A leitura do cabeçalho prevalece sobre o título do portal e o nome do ficheiro. O script recorta a faixa superior das duas primeiras páginas, ordena o texto pelas coordenadas e, se necessário, usa OCR em português. O OCR funciona através de PyMuPDF: não precisa de instalar o executável Tesseract. `setup-ocr` instala o modelo oficial com verificação SHA-256; sem o modelo, documentos sem texto legível ficam para revisão. Resultados de cabeçalhos são guardados por hash em `data/cache/` para evitar repetir OCR em duplicados.

A data do cabeçalho do Boletim tem prioridade. Em diplomas avulsos, pode confirmar o ano pela identificação do próprio acto no topo. Anos em referências de leis revogadas, propriedades do PDF ou pastas de upload não confirmam o ano. Uma publicação de 2025 pode naturalmente citar leis antigas no corpo: isso não a torna uma publicação antiga.

- `data/raw/2025/…` e anos posteriores: PDFs com ano confirmado.
- `data/review/raw/SEM_ANO/…`: PDFs cujo ano não foi confirmado; não entram em 2025 por indicação do portal.
- `data/excluded/raw/<ano>/…`: ficheiros antigos da recolha anterior, preservados fora do arquivo seleccionado.
- `data/reports/catalogo.csv` e `catalogo_2025_em_diante.csv`: apenas documentos locais confirmados desde 2025.
- `data/reports/catalogo_completo.csv`: inventário completo, com excluídos, candidatos e revisão.

O catálogo inclui `year_verified`, `year_basis`, `year_evidence` e `listed_year`, permitindo comparar o ano anunciado no site com a evidência encontrada no PDF. Novos downloads comprovadamente anteriores a 2025 são marcados `out_of_scope` e não são guardados em `raw/`. `organize --apply` também corrige documentos já descarregados. `verify` sinaliza anos/pastas incompatíveis, além de verificar a integridade.

O Tribunal Supremo dispõe agora de um adaptador para a API REST pública WordPress, que obtém o conteúdo das páginas e os anexos PDF sem depender do HTML que apresenta a verificação de navegador. A data do upload na API serve apenas à descoberta; a aceitação final continua a depender do PDF. A INM tenta os domínios com e sem `www` e aproveita PDFs publicados directamente na listagem; falhas de ligação continuam a ser reportadas como falhas.

## Recuperação de falhas de acesso

A recolha está configurada para começar em **2025** (`MIN_YEAR=2025`). O catálogo seleccionado é agora `catalogo_2025_em_diante.csv`, também disponível em `catalogo.csv`.

O cliente permite retomar falhas temporárias com espera limitada, respeita `Retry-After` e suspende pedidos a uma origem após falhas repetidas. `HOST_FAILURE_THRESHOLD=3` define o número de falhas; `HOST_COOLDOWN=120` define a pausa em segundos. Outra origem continua acessível durante essa pausa. Uma execução futura pode retomar a recolha sem duplicar PDFs já guardados.

Respostas JSON que exigem acesso pela interface e páginas de verificação de segurança são identificadas explicitamente. Não são tratadas como listagens vazias. O MozLex respondeu à pesquisa pública com HTTP 403 e `acesso: browser` na validação real; é necessário acesso disponibilizado pelo portal para automatizar essa origem. A API pública do Tribunal Supremo continua configurada como fonte alternativa de documentos.

As correcções de nomes mal codificados e os adaptadores para APIs públicas ajudam a recuperar documentos acessíveis. A implementação não resolve desafios de acesso, CAPTCHAs nem autenticação.

## Descarregar primeiro e processar OCR depois

Para recolhas maiores, `--defer-ocr` descarrega e valida os PDFs sem executar imediatamente OCR em cada ficheiro. O ano continua a ser confirmado por texto quando legível; os restantes ficam em `review/raw/SEM_ANO`. Uma confirmação anterior de OCR é reutilizada por SHA-256.

```bash
python main.py run --all-years --pages 10 --limit 1000 --defer-ocr
python main.py organize --apply
python main.py extract --limit 1000
python main.py report
```

INAMI e INP usam agora as APIs REST públicas de anexos PDF, paginadas desde `MIN_YEAR`. As datas de carregamento servem para encontrar candidatos; nunca substituem o ano impresso no documento. A varredura tem orçamento de páginas explícito e não garante esgotar todo o acervo remoto.

## Arquivo por ano / mês / série

Os PDFs e os textos usam agora a mesma organização:

```text
data/raw/2025/03 março/series-i/br-series-i-10-03-2025-n.º-50--<hash>.pdf
data/raw/2026/10 outubro/series-ii/...
data/raw/2026/SEM_MES/SEM_SERIE/...
data/text/2025/03 março/series-i/<mesmo_nome>.txt
```

O mês é escrito por extenso (`janeiro`–`dezembro`) e deriva de uma data válida do documento, compatível com o ano confirmado. `SEM_MES` significa que o mês não foi comprovado. A série I, II ou III é lida no cabeçalho do PDF, por texto e, quando necessário, OCR; não é atribuída pela categoria “Lei”, “Circular” ou pelo nome do portal. Alguns diplomas avulsos não contêm a série do Boletim; permanecem em `SEM_SERIE` até existir evidência suficiente.

```bash
python main.py organize          # simular
python main.py organize --apply  # migrar os PDFs e actualizar os caminhos no catálogo
python main.py verify
python main.py report
```

A migração também organiza `data/review/` e `data/excluded/`, preservando os ficheiros. Conteúdos com o mesmo SHA-256 partilham um único PDF físico. O catálogo seleccionado tem uma linha por conteúdo, com as fontes reunidas; `catalogo_completo.csv` conserva todos os registos de origem. PDFs com bytes diferentes, incluindo suplementos ou versões, são preservados: igualdade de título ou número, por si só, não prova que o conteúdo seja duplicado.


## Nome do Boletim conforme o cabeçalho

Exemplo de prefixo: `br-series-i-24-12-2019-n.º-248`. O ficheiro fica como `br-series-i-24-12-2019-n.º-248--<hash>.pdf`, dentro de `<ano>/12 dezembro/series-i/`. O exemplo ilustra o nome; o arquivo seleccionado continua limitado a 2025 em diante.

A ordem é **BR → série → data completa → número do Boletim**. O hash no fim evita sobrescrever suplementos, versões ou excertos com os mesmos dados de edição. O número usado é o do Boletim, não o número de uma lei citada no corpo. Os meses das pastas são escritos em português, incluindo `março`.

Sem data comprovada, usa-se `SEM_MES` na pasta e `data-desconhecida` no nome. Sem identificação de Boletim e respectivo número, o documento conserva um nome com o seu título; não se inventam dados de edição. Datas contraditórias no cabeçalho não confirmam mês nem dia. A reorganização usa uma protecção para impedir duas migrações simultâneas.

As pastas mensais seguem a ordem `01 janeiro`, `02 fevereiro`, `03 março`, …, `12 dezembro`. As pastas das séries chamam-se `series-i`, `series-ii` e `series-iii`. Exemplo: `data/raw/2026/10 outubro/series-i/br-series-i-27-10-2026-n.º-201--<hash>.pdf`.

Para rever os PDFs cuja pasta ainda tem mês ou série por confirmar, use
`python main.py organize --apply --incomplete-only --ocr-workers 4`. A leitura
inspecciona o texto das primeiras páginas e usa OCR a 300 dpi numa faixa do
cabeçalho quando faltam dados. A série, o mês e o número só são combinados
quando os identificadores disponíveis da edição são compatíveis.

A busca também inclui as secções públicas do INCM, INTIC, MEF e outros órgãos
indexados em `config/sources.json`. O leitor aceita ligações de publicação
do MEF que terminam em `/file`, além dos endereços terminados em `.pdf`.

### Pesquisa de boletins e limites de acesso

Para procurar nos portais do ICM, UFSA, MAEFP e Ministério das Finanças desde 2025, execute na pasta do projecto

```bash
.venv/bin/python main.py run --all-years --source icm,ufsa,maefp,mef --pages 12 --limit 80
```

A fila dá prioridade às séries II e III quando o portal identifica a série. A confirmação é feita no PDF. Em caso de limite temporário, o programa guarda a pausa por portal em `data/cache/pausas.sqlite3` e segue para outras origens. A próxima execução retoma os pendentes depois de terminada a pausa. Sem prazo indicado, aguarda 15 minutos para HTTP 429 na primeira ocorrência. Uma recusa de acesso, pedido de autenticação, CAPTCHA ou erro de certificado suspende a origem até intervenção. A pausa não garante que o portal volte a permitir descargas.

Para PDFs com a mesma série, número e data, a recolha normal compara também o texto e a imagem de cada página antes de reutilizar uma cópia. Formulários, assinaturas e anexos ficam fora desta comparação visual. A verificação binária continua a usar SHA-256.

### Rotação entre portais

Para trabalhar a fila já descoberta, incluindo erros anteriores, execute

```bash
.venv/bin/python main.py download --retry-errors --batch-size 3 --limit 60 --wait-seconds 1800
```

Cada portal recebe até três tentativas por turno. Depois de um limite, o lote desse portal diminui para metade, com mínimo de um. A cada turno concluído recupera uma unidade até ao máximo escolhido. Os turnos e o próximo documento ficam guardados na base de dados. Com um único portal disponível, os pedidos continuam sujeitos ao intervalo configurado e às regras do portal.

O limite de 60 tentativas é global. Quando todos os portais elegíveis estão em pausa, o programa aguarda até 1.800 segundos no total, apenas se esse tempo permitir retomar alguma fila. Por omissão, não espera. Uma verificação de segurança ou recusa de acesso suspende a origem mesmo após reiniciar o programa. Por omissão, seis falhas consecutivas também exigem intervenção. A fila com `--retry-errors` exclui registos com três eventos de erro desde a última descarga.

As opções de rotação também funcionam em `run` e `monitor`. Para repetir a pesquisa e a descarga de hora a hora após cada ciclo, use

```bash
.venv/bin/python main.py monitor --interval 3600 --batch-size 3 --limit 60
```
