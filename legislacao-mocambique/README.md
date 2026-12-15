# Legislação de Moçambique — recolha e arquivo

Aplicação Python para descobrir, descarregar, verificar, extrair texto e catalogar PDFs públicos. Inclui adaptadores INM, Banco de Moçambique, API pública da Autoridade Tributária e portais HTML/WordPress (PDF, SDM e WPDM).

## Executar

```bash
./install.sh
source .venv/bin/activate
python main.py sources
python main.py probe                         # diagnóstico de todos os portais
python main.py run --all-years --pages 5 --limit 100
python main.py verify
python main.py organize                      # simular sem alterar ficheiros/base
python main.py organize --apply              # aplicar ano, série e nomes
python main.py report
```

Para recolher apenas algumas fontes ou anos:

```bash
python main.py run --source bancomoc,at,inss --year 2026 --pages 10 --limit 50
python main.py scan --source bancomoc --years 2023,2024,2025,2026 --pages 30
python main.py download --source bancomoc --limit 100
python main.py extract --limit 100
```

`--pages` limita páginas por portal genérico e por categoria no Banco de Moçambique. INM pagina a listagem e consulta os detalhes encontrados. A AT lê uma árvore pública de documentos numa chamada. `--all-years` evita limitar a recolha ao ano corrente. O limite de download conta registos processados, incluindo reutilização de duplicados. A descoberta é limitada: uma execução não garante esgotar o arquivo histórico.

## Robots, bloqueios e recuperação

Por defeito, respeita `robots.txt`. Para a recolha pública com a política alternativa explicitamente seleccionada:

```bash
RESPECT_ROBOTS=0 python main.py run --source at --all-years --limit 50
RESPECT_ROBOTS=0 python main.py probe
```

Também pode definir `RESPECT_ROBOTS=0` no `.env`. Esta opção ignora exclusivamente a política robots; não resolve indisponibilidade, autenticação, CAPTCHA ou verificação de navegador. TLS continua verificado. Os diagnósticos distinguem problemas de rede, certificado, HTTP, manutenção, verificação de segurança e aplicações JavaScript. Um HTTP 200 não é prova de download funcional.

Erros de download não são repetidos indefinidamente nem bloqueiam a fila nova. Após corrigir a causa:

```bash
RESPECT_ROBOTS=0 python main.py download --retry-errors --limit 50
python main.py verify --repair              # recoloca PDFs ausentes/inválidos na fila
python main.py download --limit 50
```

Ficheiros inválidos do arquivo são preservados em `data/quarantine/` e retirados de `raw/` pelo comando de reparação; referências ausentes são recolocadas na fila. Fontes manuais são diagnosticadas, mas não recolhidas automaticamente. Active/desactive portais em `config/sources.json`; `--source` permite escolher explicitamente fontes desactivadas com adaptador.

## Organização e nomes

```text
data/
  raw/2023/06 junho/series-i/2023__I_SERIE__BR_110__<sha256-12>.pdf
  raw/2026/10 outubro/series-ii/...
  raw/2026/10 outubro/series-iii/...
  raw/2024/SEM_MES/SEM_SERIE/2024__SEM_SERIE__circular_01_411_1_2024__<sha256-12>.pdf
  raw/SEM_ANO/SEM_MES/SEM_SERIE/...
  text/<ano>/<mes>/<serie>/<mesmo_nome>.txt
  database/legislacao.sqlite3
  reports/catalogo.csv
  reports/portais.json
  reports/latest.md
  logs/app.log
```

O padrão é `ANO__SERIE__BR_NUMERO-ou-TITULO__HASH.pdf`. O hash distingue versões e suplementos diferentes sem sobrescrever ficheiros. O título, URL, fonte, número, data, hash completo e caminhos ficam no catálogo CSV e na base SQLite. As categorias “Leis”, “Avisos” ou “Circulares” não são séries do Boletim: ficam em `SEM_SERIE` quando o cabeçalho não comprova I, II ou III.

O cabeçalho do PDF confirma ano, série e número por texto ou OCR. O título/nome do ficheiro é apenas uma pista de descoberta. Sem confirmação no conteúdo, o PDF fica em `review/raw/SEM_ANO`; não entra no arquivo de 2026. Documentos antigos já classificados pelo script anterior podem ser corrigidos com `organize --apply`.

Ficheiros com o mesmo SHA-256 partilham um PDF físico e mantêm as várias origens no catálogo. A importação manual verifica o cabeçalho e copia documentos elegíveis para o arquivo, preservando o original:

```bash
python main.py import-pdf ~/Downloads/boletins --year 2026
```

`--year` da importação regista uma indicação; só o conteúdo do PDF confirma o ano para entrar no arquivo seleccionado. Há OCR automático do cabeçalho para confirmar metadados; PDFs sem texto integral legível continuam marcados `needs_ocr`. Os instrumentos detectados incluem referências citadas no texto; o catálogo de instrumentos não comprova que cada referência seja um diploma publicado nesse PDF nem determina vigência.

## Configuração

Ver `.env.example`. `REQUEST_DELAY` regula pausas por origem; `REQUEST_TIMEOUT`, `HTTP_RETRIES` e `MAX_DOWNLOAD_BYTES` limitam falhas e tamanho. São respeitados Crawl-delay e Request-rate quando robots está activo. Os redireccionamentos são verificados em cada destino. Downloads são escritos atomicamente e PDFs são abertos para validação antes de entrar no arquivo.

```bash
python main.py monitor --once --pages 5
python main.py monitor --interval 21600 --pages 5
```

A monitoria acompanha o ano corrente, incluindo Janeiro com o ano anterior. Não descarrega todo o histórico automaticamente.

## Testes

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

Os testes locais cobrem descargas, duplicados entre execuções, falsas respostas PDF, metadados, anos de upload, SDM/WPDM, API AT, robots, limite de tamanho, integridade e reorganização sem efeitos na simulação. Os resultados reais deste ambiente estão em `data/reports/validacao.md` e `data/reports/portais.json`. Portais em manutenção ou com desafio de segurança não são apresentados como funcionais.

## Recolha desde 2026 e confirmação do ano no PDF

A configuração actual usa `MIN_YEAR=2026`. A fila de downloads e as novas tentativas excluem anos anteriores conhecidos. `--all-years` significa agora todos os anos **dentro deste limite**, incluindo anos futuros; não recupera o histórico anterior a 2026. Para acompanhar 2026 e os anos seguintes:

```bash
python main.py setup-ocr
RESPECT_ROBOTS=0 python main.py run --all-years --pages 10 --limit 100
python main.py organize --apply
python main.py verify
python main.py report
```

A leitura do cabeçalho prevalece sobre o título do portal e o nome do ficheiro. O script recorta a faixa superior das duas primeiras páginas, ordena o texto pelas coordenadas e, se necessário, usa OCR em português. O OCR funciona através de PyMuPDF: não precisa de instalar o executável Tesseract. `setup-ocr` instala o modelo oficial com verificação SHA-256; sem o modelo, documentos sem texto legível ficam para revisão. Resultados de cabeçalhos são guardados por hash em `data/cache/` para evitar repetir OCR em duplicados.

A data do cabeçalho do Boletim tem prioridade. Em diplomas avulsos, pode confirmar o ano pela identificação do próprio acto no topo. Anos em referências de leis revogadas, propriedades do PDF ou pastas de upload não confirmam o ano. Uma publicação de 2026 pode naturalmente citar leis antigas no corpo: isso não a torna uma publicação antiga.

- `data/raw/2026/…` e anos posteriores: PDFs com ano confirmado.
- `data/review/raw/SEM_ANO/…`: PDFs cujo ano não foi confirmado; não entram em 2026 por indicação do portal.
- `data/excluded/raw/<ano>/…`: ficheiros antigos da recolha anterior, preservados fora do arquivo seleccionado.
- `data/reports/catalogo.csv` e `catalogo_2026_em_diante.csv`: apenas documentos locais confirmados desde 2026.
- `data/reports/catalogo_completo.csv`: inventário completo, com excluídos, candidatos e revisão.

O catálogo inclui `year_verified`, `year_basis`, `year_evidence` e `listed_year`, permitindo comparar o ano anunciado no site com a evidência encontrada no PDF. Novos downloads comprovadamente anteriores a 2026 são marcados `out_of_scope` e não são guardados em `raw/`. `organize --apply` também corrige documentos já descarregados. `verify` sinaliza anos/pastas incompatíveis, além de verificar a integridade.

O Tribunal Supremo dispõe agora de um adaptador para a API REST pública WordPress, que obtém o conteúdo das páginas e os anexos PDF sem depender do HTML que apresenta a verificação de navegador. A data do upload na API serve apenas à descoberta; a aceitação final continua a depender do PDF. A INM tenta os domínios com e sem `www` e aproveita PDFs publicados directamente na listagem; falhas de ligação continuam a ser reportadas como falhas.

## Recuperação de falhas de acesso

A recolha está configurada para começar em **2025** (`MIN_YEAR=2025`). O catálogo seleccionado é agora `catalogo_2025_em_diante.csv`, também disponível em `catalogo.csv`.

O cliente repete falhas temporárias com espera limitada, respeita `Retry-After` e suspende pedidos a uma origem após falhas repetidas. `HOST_FAILURE_THRESHOLD=3` define o número de falhas; `HOST_COOLDOWN=120` define a pausa em segundos. Outra origem continua acessível durante essa pausa. Uma execução futura pode retomar a recolha sem duplicar PDFs já guardados.

Respostas JSON que exigem acesso pela interface e páginas de verificação de segurança são identificadas explicitamente. Não são tratadas como listagens vazias. O MozLex respondeu à pesquisa pública com HTTP 403 e `acesso: browser` na validação real; é necessário acesso disponibilizado pelo portal para automatizar essa origem. A API pública do Tribunal Supremo continua configurada como fonte alternativa de documentos.

As correcções de nomes mal codificados e os adaptadores para APIs públicas ajudam a recuperar documentos acessíveis. A implementação não resolve desafios de acesso, CAPTCHAs nem autenticação. `RESPECT_ROBOTS=0` altera apenas a política robots, não estes controlos.

## Descarregar primeiro e processar OCR depois

Para recolhas maiores, `--defer-ocr` descarrega e valida os PDFs sem executar imediatamente OCR em cada ficheiro. O ano continua a ser confirmado por texto quando legível; os restantes ficam em `review/raw/SEM_ANO`. Uma confirmação anterior de OCR é reutilizada por SHA-256.

```bash
RESPECT_ROBOTS=0 python main.py run --all-years --pages 10 --limit 1000 --defer-ocr
python main.py organize --apply
python main.py extract --limit 1000
python main.py report
```

INAMI e INP usam agora as APIs REST públicas de anexos PDF, paginadas desde `MIN_YEAR`. As datas de carregamento servem para encontrar candidatos; nunca substituem o ano impresso no documento. A varredura tem orçamento de páginas explícito e não garante esgotar todo o acervo remoto.

## Arquivo por ano / mês / série

Os PDFs e os textos usam agora a mesma organização:

```text
data/raw/2025/03 março/series-i/2025__I_SERIE__BR_050__<hash>.pdf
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
