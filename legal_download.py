"""Download every document attached to a list of court cases.

The portal's login needs a real browser (JavaScript form, pop-ups, cookie
banner). Nothing after that does: documents are listed and served by plain
HTTP endpoints. So Selenium logs in once, hands its cookies to requests, and
the downloads run in parallel threads. The session is renewed for every chunk
of cases, before it can expire.

    python legal_download.py cases.xlsx --column ID_PROCESSO --out downloads
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import requests

log = logging.getLogger("legal_download")


@dataclass
class Config:
    login_url: str
    api_url: str
    user: str
    password: str
    headless: bool = True

    @classmethod
    def from_env(cls) -> "Config":
        try:
            from dotenv import load_dotenv
            load_dotenv()
        except ImportError:
            pass
        missing = [k for k in ("PORTAL_LOGIN_URL", "PORTAL_API_URL", "PORTAL_USER", "PORTAL_PASSWORD")
                   if not os.getenv(k)]
        if missing:
            raise SystemExit(f"Set {', '.join(missing)} in the environment or in .env (see .env.example)")
        return cls(os.environ["PORTAL_LOGIN_URL"], os.environ["PORTAL_API_URL"],
                   os.environ["PORTAL_USER"], os.environ["PORTAL_PASSWORD"],
                   os.getenv("HEADLESS", "1") != "0")


def login_cookies(cfg: Config) -> dict[str, str]:
    """Log in with a real browser and return the session cookies."""
    from selenium import webdriver
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait

    options = webdriver.ChromeOptions()
    if cfg.headless:
        options.add_argument("--headless=new")
    driver = webdriver.Chrome(options=options)
    try:
        wait = WebDriverWait(driver, 30)
        driver.get(cfg.login_url)
        wait.until(EC.visibility_of_element_located((By.NAME, "LOGIN"))).send_keys(cfg.user)
        password = wait.until(EC.visibility_of_element_located((By.NAME, "SENHA_TMP")))
        password.send_keys(cfg.password, Keys.RETURN)
        # The portal may open notices after login; close them if they appear.
        for element_id in ("ext-gen83", "ext-gen22"):
            try:
                WebDriverWait(driver, 5).until(EC.element_to_be_clickable((By.ID, element_id))).click()
            except Exception:
                pass
        try:
            WebDriverWait(driver, 5).until(
                EC.element_to_be_clickable((By.XPATH, "/html/body/div[1]/div/a"))).click()
        except Exception:
            pass
        time.sleep(2)
        return {c["name"]: c["value"] for c in driver.get_cookies()}
    finally:
        driver.quit()


ROWS = re.compile(r'"rows"\s*:\s*(\[.*?\])\s*,\s*"msgs"', re.DOTALL)


def parse_rows(text: str) -> list[dict]:
    """Pull the JSON list of rows out of the portal's JSONP response."""
    match = ROWS.search(text)
    return json.loads(match.group(1)) if match else []


def list_documents(session: requests.Session, cfg: Config, case_id: str) -> list[str]:
    params = {
        "service": "DocumentoProcessoService", "METHOD": "obtemLista", "serviceMethod": "lista",
        "ID_PROCESSO": case_id, "start": "0", "limit": "200", "is_sharing": "false",
        "labelValue": "", "_dc": str(int(time.time() * 1000)), "callback": "stcCallback1007",
    }
    response = session.get(cfg.api_url, params=params, timeout=60)
    response.raise_for_status()
    return [str(row["ID_PROCESSO_DOCUMENTO"]) for row in parse_rows(response.text)]


def download_params(case_id: str, doc_ids: list[str], variant: int) -> dict[str, str]:
    """The portal accepts two layouts of the same request; the second is a fallback."""
    prefix = ("ext-comp-1074", "ext-comp-1085") if variant == 0 else ("ext-comp-1072", "ext-comp-1083")
    return {
        prefix[0]: "20", prefix[1]: "", "METHOD": "multipleDownload", "FILTRO": "",
        "ID_PROCESSO": case_id, "ID_PROCESSO_DOCUMENTO": doc_ids[0],
        "MULTIPLEID": ",".join(doc_ids), "ID_PROCESSO_EVENTO": "",
    }


def download_case(cookies: dict[str, str], cfg: Config, case_id: str, out_dir: Path) -> dict:
    session = requests.Session()
    session.cookies.update(cookies)
    try:
        doc_ids = list_documents(session, cfg, case_id)
        if not doc_ids:
            return {"case_id": case_id, "documents": 0, "status": "no documents", "file": ""}
        for variant in (0, 1):
            response = session.get(cfg.api_url, params=download_params(case_id, doc_ids, variant), timeout=300)
            if response.status_code != 500:
                break
        response.raise_for_status()
        target = out_dir / f"{case_id}.zip"
        target.write_bytes(response.content)
        return {"case_id": case_id, "documents": len(doc_ids), "status": "ok", "file": str(target)}
    except Exception as exc:
        log.warning("case %s failed: %s", case_id, exc)
        return {"case_id": case_id, "documents": 0, "status": f"error: {exc}", "file": ""}


def chunks(items: list[str], size: int) -> list[list[str]]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def run(case_ids: list[str], cfg: Config, out_dir: Path, chunk_size: int = 10, workers: int = 5,
        get_cookies=login_cookies) -> list[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    for i, chunk in enumerate(chunks(case_ids, chunk_size), start=1):
        log.info("chunk %d: logging in for %d cases", i, len(chunk))
        cookies = get_cookies(cfg)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results += list(pool.map(lambda c: download_case(cookies, cfg, c, out_dir), chunk))
    with open(out_dir / "report.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["case_id", "documents", "status", "file"])
        writer.writeheader()
        writer.writerows(results)
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("cases", help="Excel or CSV file with the case IDs")
    parser.add_argument("--column", default="ID_PROCESSO")
    parser.add_argument("--out", default="downloads", type=Path)
    parser.add_argument("--chunk", default=10, type=int, help="cases per login")
    parser.add_argument("--workers", default=5, type=int)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    import pandas as pd
    read = pd.read_csv if args.cases.endswith(".csv") else pd.read_excel
    case_ids = read(args.cases, dtype=str)[args.column].dropna().str.strip().tolist()
    results = run(case_ids, Config.from_env(), args.out, args.chunk, args.workers)
    ok = sum(r["status"] == "ok" for r in results)
    print(f"{ok}/{len(results)} cases downloaded; see {args.out / 'report.csv'}")


if __name__ == "__main__":
    main()
