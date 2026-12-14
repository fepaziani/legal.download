# legal.download

Downloads every document attached to a list of court cases, one zip per case, from a portal that only lets you in through a browser login.

I wrote it for dispute work at a consulting firm, where the files of every lawsuit on a list had to be pulled from a court portal one case at a time.

## How it works

The login needs a real browser: a JavaScript form, notices that pop up after it and a cookie banner. Nothing after the login does. The portal lists and serves documents through plain HTTP endpoints, so the script splits the work:

1. **Selenium logs in once** and hands the session cookies to `requests`.
2. **`requests` lists each case's documents** and downloads them all in one zip, with several cases in parallel threads.
3. **The session is renewed for every chunk of cases** (10 by default), before it can expire.
4. If the portal answers 500 to the download request, the script retries with the alternative request layout the portal also accepts.
5. A failed case is logged in `report.csv` and the run goes on.

[Document.Downloader](https://github.com/fepaziani/Document.Downloader) was the first version, which clicked through the browser for every case. Moving the downloads out of the browser is what made the parallel version possible.

## Run it

```bash
pip install -r requirements.txt
cp .env.example .env          # portal URLs and your credentials
python legal_download.py cases.xlsx --column ID_PROCESSO --out downloads --workers 5
```

Output: `downloads/<case id>.zip` for each case and `downloads/report.csv` with the number of documents and the status of every case.

The endpoint and field names match the ExtJS portal I used. Another portal needs its own URLs in `.env` and probably its own `parse_rows`. Use it only with an account that is allowed to see those cases, and keep the worker count low enough not to strain the portal.

## Tests

```bash
pytest
```

The tests run without a browser or network: they cover parsing the portal's JSONP response, the request parameters, the fallback on HTTP 500 and a failed case not stopping the run.
