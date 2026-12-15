# Fase 2 — Arquitectura da recolha desde 2025

Mantêm-se os adaptadores, o arquivo de originais, SQLite e a interface de comandos.
O monitor consulta o intervalo desde 2025 numa passagem por fonte. Cada adaptador
pagina dentro do orçamento e o catálogo confirma o ano no PDF. As séries II e III
mantêm prioridade. O limite de páginas pode exigir novas execuções com um orçamento maior.

| Componente | Responsabilidade |
| --- | --- |
| main e config/sources.json | Fontes, comandos, limites e monitor |
| scraper/http e scraper/control | Sessões HTTP por origem, regras, exclusão por domínio, pausas, incidentes e cache |
| scraper/privacy | Permissões e registos mínimos com rotação |
| scraper/sources | Descoberta em páginas e APIs públicas |
| scraper/pipeline, metadata e ocr | Fila, validação, OCR e arquivo |
| scraper/db, utils e report | Referências, páginas, origens, hash, indicadores e lacunas |

O cliente HTTP dispensa um navegador e não acede a perfis pessoais. Cada origem tem
uma sessão volátil. Não há autorização para persistir cookies de autenticação.
Os pedidos de acesso restrito ficam suspensos até intervenção. A retoma manual
não elimina limites temporais, nem concede autorização no portal.

A migração prevista é aditiva. O catálogo recebe uma coluna opcional de página por
instrumento. As tabelas de controlo ficam na cache junto às pausas antigas. Não se
reescrevem PDFs nem caminhos. Antes de instalar, guardar cópia da base e parar os
monitores antigos. Validar a migração em cópia. O código anterior ignora a coluna
nova, mas não reconhece as suspensões novas e não deve voltar a consultar portais
suspensos. Não activar serviços durante a validação.
