# Miss Ada · Probabilidades do jogo

App (PWA) da família dos Misters do Júlio. Para cada jogo de futebol diz, **em percentagem e sem odds**, o que pode acontecer:
golos, cantos, cartões amarelos, remates, remates à baliza, faltas, ambas marcam, vermelho e penálti — ajustado ao **árbitro**
(quando se sabe quem apita) e aos **dérbis**. Não mexe em nenhum outro Mister.

- **App:** `index.html` (GitHub Pages, ramo `main`). Lê `https://raw.githubusercontent.com/juliomcm-tech/miss-ada/dados/ada.json`.
- **Robô:** `robo/ada.py` no GitHub Actions (`.github/workflows/ada.yml`), de 2 em 2 horas. Grava tudo no ramo `dados`
  (um só commit, para o repositório não crescer).
- **Fontes grátis (só leitura):** ESPN (jogos, estatísticas por jogo e penáltis) e football-data.co.uk (árbitro em Inglaterra e Escócia).
  A ESPN deixou de publicar o árbitro em outubro de 2026; nas outras ligas a ficha diz «árbitro ainda não se sabe».
- **Ligas:** Liga Portugal, Premier League, Championship, La Liga e La Liga 2, Serie A e B, Bundesliga e 2. Bundesliga, Ligue 1 e 2, Eredivisie, Escócia, Turquia.

## Modelo (`robo/modelo.py`)
Força «a favor» e «contra» de cada equipa em cada estatística, relativa à média da liga, com os jogos recentes a pesar mais
(meia-vida 250 dias) e encolhida para a média (20 jogos «fictícios»). Total esperado → binomial negativa (Poisson nos golos).
Árbitro: razão entre os cartões que mostra e a média da liga (encolhida). Dérbi: aprendido com os dérbis passados.

## Estudo às cegas (dez 2026)
7.959 jogos da Premier League e 2.046 da Liga Portugal, cada um previsto só com os anteriores:
- «Mais de 2,5 cartões» (Portugal): prometia 85%, saiu 85% (1.471 jogos). «Mais de 6,5 à baliza» (Inglaterra): 91% / 91%.
- Dérbis: Portugal 6,6 amarelos contra 4,7 e quase o dobro dos vermelhos; Inglaterra 4,2 contra 3,3.
- Mais previsíveis: remates, à baliza, cartões, faltas. Menos: cantos e golos. Vermelhos e penáltis ficam perto da média da liga.

## Prestar contas
Cada previsão fica congelada no apito (`previsoes.json`) e é conferida depois. Os agregados vão para `estatisticas.json`,
os últimos jogos para `recentes.json` e o detalhe de cada mês para `arquivo/AAAA-MM.json`.

Simulação e estudo: sem dinheiro real, sem apostas. +18 · Joga com responsabilidade. © 2026 Júlio Melo
