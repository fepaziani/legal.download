from pathlib import Path

import legal_download as ld

JSONP = ('stcCallback1007({"success":true,"rows":[{"ID_PROCESSO_DOCUMENTO":101,"NOME":"Petição"},'
         '{"ID_PROCESSO_DOCUMENTO":102,"NOME":"Sentença"}],"msgs":[]});')
CFG = ld.Config("https://portal.example/login", "https://portal.example/api", "user", "secret")


class FakeResponse:
    def __init__(self, status=200, text="", content=b""):
        self.status_code, self.text, self.content = status, text, content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def test_parse_rows_reads_the_jsonp_payload():
    rows = ld.parse_rows(JSONP)
    assert [r["ID_PROCESSO_DOCUMENTO"] for r in rows] == [101, 102]
    assert ld.parse_rows("stcCallback1007({})") == []


def test_download_params_join_ids_as_text():
    params = ld.download_params("555", ["101", "102"], variant=0)
    assert params["MULTIPLEID"] == "101,102" and params["ID_PROCESSO"] == "555"
    assert "ext-comp-1072" in ld.download_params("555", ["101"], variant=1)


def test_chunks():
    assert ld.chunks(list("abcde"), 2) == [["a", "b"], ["c", "d"], ["e"]]


def test_falls_back_to_second_layout_and_writes_zip(monkeypatch, tmp_path: Path):
    calls = []

    def fake_get(self, url, params=None, timeout=None):
        calls.append(params.get("METHOD"))
        if params.get("METHOD") == "obtemLista":
            return FakeResponse(text=JSONP)
        if "ext-comp-1074" in params:
            return FakeResponse(status=500)
        return FakeResponse(content=b"PK fake zip")

    monkeypatch.setattr(ld.requests.Session, "get", fake_get)
    results = ld.run(["555"], CFG, tmp_path, get_cookies=lambda cfg: {"JSESSIONID": "x"})
    assert results[0]["status"] == "ok" and results[0]["documents"] == 2
    assert (tmp_path / "555.zip").read_bytes() == b"PK fake zip"
    assert calls == ["obtemLista", "multipleDownload", "multipleDownload"]
    assert (tmp_path / "report.csv").exists()


def test_one_failed_case_does_not_stop_the_run(monkeypatch, tmp_path: Path):
    def fake_get(self, url, params=None, timeout=None):
        if params.get("ID_PROCESSO") == "bad":
            return FakeResponse(status=403)
        if params.get("METHOD") == "obtemLista":
            return FakeResponse(text=JSONP)
        return FakeResponse(content=b"PK")

    monkeypatch.setattr(ld.requests.Session, "get", fake_get)
    results = ld.run(["bad", "good"], CFG, tmp_path, get_cookies=lambda cfg: {})
    assert [r["status"][:5] for r in results] == ["error", "ok"]
