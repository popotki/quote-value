# quote-value

Confronta le quote di Lottomatica con la linea di Pinnacle (margine tolto) sulle partite di Serie A e mostra dove c'è valore.

- `fetch_odds.py` scarica le quote da OddsPapi e scrive `docs/data.json`.
- `.github/workflows/update.yml` lo esegue martedì e venerdì (e a richiesta). Serve il segreto `ODDSPAPI_KEY`.
- `docs/index.html` è la pagina per il telefono, servita da GitHub Pages.

Piano gratuito OddsPapi: 250 richieste al mese. Ogni partita controllata costa una richiesta, più due per fixtures e account. Lo script si ferma da solo quando la quota sta per finire.

Non è una garanzia di guadagno: il valore stimato può essere sbagliato e le quote cambiano.
