"""
Robô diário do Painel de Fundos.

1. Baixa o Informe Diário da CVM (cota, PL e cotistas de todos os fundos)
   e guarda só os CNPJs listados em fundos.csv.
2. Baixa o CDI diário do Banco Central (SGS, série 12).
3. Calcula retorno e % do CDI por período e gera docs/dados.json,
   que o painel (docs/index.html) lê.

Para trocar os fundos, edite só o fundos.csv. O robô completa o histórico
dos fundos novos sozinho na próxima execução.
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
import time
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import requests

RAIZ = Path(__file__).resolve().parents[1]
ARQ_FUNDOS = RAIZ / "fundos.csv"
ARQ_COTAS = RAIZ / "data" / "cotas.csv"
ARQ_CDI = RAIZ / "data" / "cdi.csv"
ARQ_SAIDA = RAIZ / "docs" / "dados.json"

URL_CVM = "https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/DADOS/inf_diario_fi_{ym}.zip"
URL_BCB = (
    "https://api.bcb.gov.br/dados/serie/bcdata.sgs.12/dados"
    "?formato=json&dataInicial={ini}&dataFinal={fim}"
)

MESES_HISTORICO = 37  # 36 meses de janela + 1 de folga
# Para testes locais: pasta com os zips da CVM e um cdi.json no lugar da internet
FIXTURES = os.environ.get("PAINEL_FIXTURES")
HOJE = date.fromisoformat(os.environ["PAINEL_HOJE"]) if os.environ.get("PAINEL_HOJE") else date.today()

SESSAO = requests.Session()
SESSAO.headers["User-Agent"] = "painel-fundos/1.0 (uso pessoal)"


def so_digitos(txt: str) -> str:
    return re.sub(r"\D", "", str(txt))


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def baixar(url: str, tentativas: int = 4) -> bytes | None:
    """Baixa com novas tentativas. Devolve None se o arquivo não existe (404)."""
    for i in range(tentativas):
        try:
            r = SESSAO.get(url, timeout=180)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.content
        except requests.RequestException as e:
            espera = 10 * (i + 1)
            log(f"falha em {url} ({e}); nova tentativa em {espera}s")
            time.sleep(espera)
    raise RuntimeError(f"não consegui baixar {url}")


# ----------------------------------------------------------------- fundos

def ler_fundos() -> pd.DataFrame:
    f = pd.read_csv(ARQ_FUNDOS, sep=";", dtype=str).fillna("")
    f["cnpj_num"] = f["cnpj"].map(so_digitos)
    ruins = f[f["cnpj_num"].str.len() != 14]
    if len(ruins):
        raise SystemExit(f"CNPJ inválido em fundos.csv: {ruins['codigo'].tolist()}")
    return f


# ----------------------------------------------------------------- CVM

def meses_entre(ini: date, fim: date) -> list[str]:
    ms, d = [], date(ini.year, ini.month, 1)
    while d <= fim:
        ms.append(f"{d.year}{d.month:02d}")
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return ms


def conteudo_mes(ym: str) -> bytes | None:
    if FIXTURES:
        p = Path(FIXTURES) / f"inf_diario_fi_{ym}.zip"
        return p.read_bytes() if p.exists() else None
    return baixar(URL_CVM.format(ym=ym))


def ler_mes_cvm(ym: str, cnpjs: set[str]) -> pd.DataFrame:
    """Lê o zip do mês e devolve só as linhas dos CNPJs pedidos.

    O cabeçalho é lido pelo nome, então funciona tanto no layout antigo
    (CNPJ_FUNDO) quanto no da Resolução 175 (CNPJ_FUNDO_CLASSE, ID_SUBCLASSE).
    """
    bruto = conteudo_mes(ym)
    if bruto is None:
        log(f"{ym}: arquivo ainda não publicado")
        return pd.DataFrame()
    partes = []
    with zipfile.ZipFile(io.BytesIO(bruto)) as z:
        for nome in z.namelist():
            if not nome.lower().endswith(".csv"):
                continue
            with z.open(nome) as fh:
                texto = io.TextIOWrapper(fh, encoding="latin-1", newline="")
                cab = texto.readline().strip().split(";")
                col = {c.upper(): c for c in cab}
                c_cnpj = next(c for c in cab if c.upper().startswith("CNPJ"))
                c_sub = col.get("ID_SUBCLASSE")
                usar = [c_cnpj, col["DT_COMPTC"], col["VL_QUOTA"], col["VL_PATRIM_LIQ"], col["NR_COTST"]]
                if c_sub:
                    usar.append(c_sub)
                leitor = pd.read_csv(
                    texto, sep=";", names=cab, header=None, usecols=usar,
                    dtype=str, chunksize=200_000,
                )
                for bloco in leitor:
                    bloco["cnpj"] = bloco[c_cnpj].str.replace(r"\D", "", regex=True)
                    bloco = bloco[bloco["cnpj"].isin(cnpjs)]
                    if bloco.empty:
                        continue
                    sub = bloco[c_sub].fillna("") if c_sub else ""
                    partes.append(pd.DataFrame({
                        "data": bloco[col["DT_COMPTC"]],
                        "cnpj": bloco["cnpj"],
                        "cota": pd.to_numeric(bloco[col["VL_QUOTA"]], errors="coerce"),
                        "pl": pd.to_numeric(bloco[col["VL_PATRIM_LIQ"]], errors="coerce"),
                        "cotistas": pd.to_numeric(bloco[col["NR_COTST"]], errors="coerce"),
                        "sub": sub,
                    }))
    if not partes:
        log(f"{ym}: nenhum dos fundos encontrado")
        return pd.DataFrame()
    df = pd.concat(partes)
    # Classe com subclasses: fica a linha da classe (sem subclasse); se só
    # houver subclasses, fica a primeira, para não misturar cotas diferentes.
    df = df.sort_values(["cnpj", "data", "sub"]).drop_duplicates(["cnpj", "data"], keep="first")
    df = df.drop(columns="sub").dropna(subset=["cota"])
    df = df[df["cota"] > 0]
    log(f"{ym}: {len(df)} linhas de {df['cnpj'].nunique()} fundos")
    return df


def atualizar_cotas(fundos: pd.DataFrame) -> pd.DataFrame:
    cnpjs = set(fundos["cnpj_num"])
    if ARQ_COTAS.exists():
        base = pd.read_csv(ARQ_COTAS, dtype={"cnpj": str})
    else:
        base = pd.DataFrame(columns=["data", "cnpj", "cota", "pl", "cotistas"])

    ini_hist = date(HOJE.year, HOJE.month, 1) - pd.DateOffset(months=MESES_HISTORICO)
    ini_hist = ini_hist.date()
    sem_hist = cnpjs - set(base["cnpj"].astype(str))

    if base.empty or sem_hist:
        # Primeira execução ou fundo novo na lista: carrega o histórico todo
        alvo = cnpjs if base.empty else sem_hist
        meses = meses_entre(ini_hist, HOJE)
        log(f"carregando histórico de {len(alvo)} fundo(s), {len(meses)} meses")
        novos = [ler_mes_cvm(ym, alvo) for ym in meses]
        base = pd.concat([base, *novos])

    # Rotina diária: a CVM republica o mês atual e o anterior todo dia
    ant = date(HOJE.year, HOJE.month, 1) - timedelta(days=1)
    recentes = [ler_mes_cvm(ym, cnpjs) for ym in meses_entre(ant, HOJE)]
    base = pd.concat([base, *recentes])

    base["cnpj"] = base["cnpj"].astype(str).str.zfill(14)
    base = (base[base["cnpj"].isin(cnpjs)]
            .drop_duplicates(["cnpj", "data"], keep="last")
            .sort_values(["cnpj", "data"]))
    base = base[base["data"] >= ini_hist.isoformat()]
    ARQ_COTAS.parent.mkdir(exist_ok=True)
    base.to_csv(ARQ_COTAS, index=False)
    return base


# ----------------------------------------------------------------- CDI

def atualizar_cdi(desde: date) -> pd.Series:
    """CDI diário em % ao dia, indexado pela data. O BCB limita 10 anos por consulta."""
    if FIXTURES:
        dados = json.loads((Path(FIXTURES) / "cdi.json").read_text())
    else:
        dados, ini = [], desde
        while ini <= HOJE:
            fim = min(HOJE, ini + timedelta(days=3650))
            bruto = baixar(URL_BCB.format(ini=f"{ini:%d/%m/%Y}", fim=f"{fim:%d/%m/%Y}"))
            dados += json.loads(bruto) if bruto else []
            ini = fim + timedelta(days=1)
    if not dados:
        raise RuntimeError("Banco Central não devolveu o CDI")
    cdi = pd.DataFrame(dados)
    cdi["data"] = pd.to_datetime(cdi["data"], format="%d/%m/%Y").dt.date.astype(str)
    cdi["taxa"] = pd.to_numeric(cdi["valor"])
    cdi = cdi.drop_duplicates("data").sort_values("data")
    cdi[["data", "taxa"]].to_csv(ARQ_CDI, index=False)
    return cdi.set_index("data")["taxa"]


# ----------------------------------------------------------------- contas

def janelas(ref: date) -> dict[str, date]:
    """Data-base de cada período: o retorno vai do fechamento dessa data até ref."""
    um_dia = None  # resolvido pela cota anterior disponível
    return {
        "dia": um_dia,
        "mes": date(ref.year, ref.month, 1) - timedelta(days=1),
        "ano": date(ref.year - 1, 12, 31),
        "m12": (pd.Timestamp(ref) - pd.DateOffset(months=12)).date(),
        "m24": (pd.Timestamp(ref) - pd.DateOffset(months=24)).date(),
        "m36": (pd.Timestamp(ref) - pd.DateOffset(months=36)).date(),
    }


def fator_cdi(cdi: pd.Series, ini: str, fim: str) -> float:
    """CDI acumulado entre dois fechamentos.

    A taxa DI de um dia remunera daquele dia para o seguinte, então a cota de
    `fim` contra a de `ini` carrega as taxas das datas em [ini, fim).
    """
    trecho = cdi[(cdi.index >= ini) & (cdi.index < fim)]
    return float((1 + trecho / 100).prod())


def calcular(fundos: pd.DataFrame, cotas: pd.DataFrame, cdi: pd.Series) -> dict:
    saida_fundos = []
    datas_ref = []
    for _, f in fundos.iterrows():
        s = cotas[cotas["cnpj"] == f["cnpj_num"]].set_index("data")
        item = {
            "codigo": f["codigo"], "nome": f["nome"], "cnpj": f["cnpj"],
            "grupo": f["grupo"], "familia": f.get("familia", ""),
            "instituicao": f.get("instituicao", ""),
            "ref": None, "pl": None, "cotistas": None,
            "periodos": {}, "serie": [],
        }
        if s.empty:
            item["aviso"] = "Sem dados na CVM para este CNPJ"
            saida_fundos.append(item)
            continue
        ref = s.index[-1]
        datas_ref.append(ref)
        ult = s.iloc[-1]
        item.update(ref=ref, pl=float(ult["pl"]), cotistas=int(ult["cotistas"]) if pd.notna(ult["cotistas"]) else None)
        primeira = s.index[0]
        for nome, base_dt in janelas(date.fromisoformat(ref)).items():
            if nome == "dia":
                if len(s) < 2:
                    continue
                d0 = s.index[-2]
            else:
                ant = s[s.index <= base_dt.isoformat()]
                if ant.empty:
                    continue  # histórico do fundo não cobre o período
                d0 = ant.index[-1]
                # se a última cota disponível estiver muito antes da data-base,
                # o fundo não tinha cota naquela época: não inventa número
                if (base_dt - date.fromisoformat(d0)).days > 10:
                    continue
            r = float(s.loc[ref, "cota"] / s.loc[d0, "cota"] - 1)
            c = fator_cdi(cdi, d0, ref) - 1
            item["periodos"][nome] = {
                "ret": r, "cdi": c,
                "pct_cdi": (r / c) if c > 0 else None,
                "desde": d0,
            }
        item["inicio_dados"] = primeira
        item["serie"] = [[d, round(float(v), 8)] for d, v in s["cota"].items()]
        saida_fundos.append(item)

    ref_geral = max(datas_ref) if datas_ref else None
    cdi_bench = {}
    if ref_geral:
        for nome, base_dt in janelas(date.fromisoformat(ref_geral)).items():
            # mesma regra dos fundos: parte do último dia útil até a data-base
            if nome == "dia":
                d0 = cdi[cdi.index < ref_geral].index[-1]
            else:
                d0 = cdi[cdi.index <= base_dt.isoformat()].index[-1]
            cdi_bench[nome] = fator_cdi(cdi, d0, ref_geral) - 1

    return {
        "gerado_em": datetime.now().astimezone().isoformat(timespec="minutes"),
        "data_ref": ref_geral,
        "cdi": {"periodos": cdi_bench, "serie": [[d, v] for d, v in cdi.items()]},
        "fundos": saida_fundos,
    }


def main() -> int:
    fundos = ler_fundos()
    cotas = atualizar_cotas(fundos)
    desde = date.fromisoformat(cotas["data"].min()) - timedelta(days=10) if not cotas.empty else HOJE
    cdi = atualizar_cdi(desde)
    dados = calcular(fundos, cotas, cdi)
    ARQ_SAIDA.write_text(json.dumps(dados, ensure_ascii=False, separators=(",", ":")))
    faltando = [f["codigo"] for f in dados["fundos"] if f.get("aviso")]
    log(f"ok: referência {dados['data_ref']}, {len(dados['fundos'])} fundos")
    if faltando:
        log(f"atenção, sem dados: {', '.join(faltando)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
