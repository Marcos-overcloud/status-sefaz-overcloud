#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Coleta o status do serviço "Status Serviço4" no Portal Nacional da NF-e.
Só substitui status.json quando a página e todos os autorizadores esperados
forem interpretados com sucesso. Em caso de falha, preserva o último JSON válido.
"""
import json
import os
import re
import ssl
import tempfile
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup
import certifi

URL_NFE = (
    "https://www.nfe.fazenda.gov.br/portal/disponibilidade.aspx"
    "?versao=0.00&tipoConteudo=P2c98tUpxrI="
)
ARQUIVO_STATUS = Path(__file__).resolve().parent / "status.json"

AUTORIZADORES_ESPERADOS = {
    "AM", "BA", "GO", "MG", "MS", "MT", "PE", "PR", "RS", "SP",
    "SVAN", "SVRS", "SVC-AN", "SVC-RS",
}


def normalizar_status(celula):
    """Lê cor do ícone/alt/title/texto; não transforma desconhecido em vermelho."""
    img = celula.find("img")
    partes = [celula.get_text(" ", strip=True)]
    if img:
        partes.extend([
            img.get("src", ""),
            img.get("alt", ""),
            img.get("title", ""),
        ])
    texto = " ".join(partes).lower()

    if "verde" in texto or "green" in texto:
        return "verde"
    if "amarela" in texto or "amarelo" in texto or "yellow" in texto:
        return "amarelo"
    if "vermelha" in texto or "vermelho" in texto or "red" in texto:
        return "vermelho"

    raise ValueError(f"Ícone/status não reconhecido na célula: {texto[:160]!r}")


def extrair_horario_oficial(texto_pagina):
    """Obtém o horário de verificação informado pelo próprio portal."""
    padrao = (
        r"Última\s+Verificação\s*:?\s*"
        r"(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2})"
    )
    encontrado = re.search(padrao, texto_pagina, flags=re.IGNORECASE)
    if not encontrado:
        raise ValueError("O portal não informou 'Última Verificação'; coleta cancelada.")
    # Valida a data para não publicar uma string inválida.
    datetime.strptime(encontrado.group(1), "%d/%m/%Y %H:%M:%S")
    return encontrado.group(1)


def localizar_tabela(soup):
    """Prefere a tabela conhecida e usa os cabeçalhos como fallback."""
    tabela = soup.find("table", class_="tabelaListagemDados")
    if tabela:
        return tabela

    for candidata in soup.find_all("table"):
        cabecalho = candidata.get_text(" ", strip=True).lower()
        if "autorizador" in cabecalho and "status serviço" in cabecalho:
            return candidata
    raise ValueError("Tabela de disponibilidade da NF-e não encontrada.")


def coletar_status_html(html):
    soup = BeautifulSoup(html, "html.parser")
    texto_pagina = soup.get_text(" ", strip=True)
    atualizado_em = extrair_horario_oficial(texto_pagina)
    tabela = localizar_tabela(soup)

    dados = {}
    for linha in tabela.find_all("tr"):
        colunas = linha.find_all(["td", "th"], recursive=False)
        if len(colunas) < 6 or colunas[0].name == "th":
            continue

        autorizador = colunas[0].get_text(" ", strip=True).upper()
        autorizador = re.sub(r"\s+", "", autorizador)
        if autorizador not in AUTORIZADORES_ESPERADOS:
            continue

        # Ordem oficial: Autorizador, Autorização, Retorno, Inutilização,
        # Consulta Protocolo, Status Serviço, Tempo Médio...
        dados[autorizador] = normalizar_status(colunas[5])

    faltantes = sorted(AUTORIZADORES_ESPERADOS - set(dados))
    if faltantes:
        raise ValueError(
            "Coleta incompleta; autorizadores ausentes: " + ", ".join(faltantes)
        )

    return {"atualizado_em": atualizado_em, "nfe": dados}


def baixar_pagina():
    """Baixa a página com TLS validado, sessão/cookies e limite de redirects."""
    ca_bundle = os.environ.get("OVERCLOUD_CA_BUNDLE", certifi.where())
    sessao = requests.Session()
    sessao.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Referer": "https://www.nfe.fazenda.gov.br/portal/",
    })
    politica_retry = Retry(
        total=3,
        connect=3,
        read=3,
        backoff_factor=1,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET"]),
        raise_on_status=False,
    )
    sessao.mount("https://", HTTPAdapter(max_retries=politica_retry))

    try:
        resposta = sessao.get(
            URL_NFE,
            timeout=(15, 40),
            verify=ca_bundle,       # valida CA e hostname; nunca desativar
            allow_redirects=True,
        )
    except requests.exceptions.TooManyRedirects as erro:
        historico = getattr(erro.response, "history", []) if erro.response else []
        destinos = [f"{r.status_code} {r.url} -> {r.headers.get('Location', '')}" for r in historico]
        detalhe = " | ".join(destinos[-5:]) or str(erro)
        raise RuntimeError(
            "O portal entrou em ciclo de redirecionamento HTTP. "
            "Nenhum dado foi publicado. Últimos redirecionamentos: " + detalhe
        ) from erro
    except requests.exceptions.SSLError as erro:
        raise RuntimeError(
            "Falha na validação TLS/SSL do portal. A validação foi mantida ativa. "
            f"Detalhe: {erro}"
        ) from erro
    except requests.exceptions.RequestException as erro:
        raise RuntimeError(f"Falha de conexão com o Portal NF-e: {erro}") from erro

    if resposta.status_code != 200:
        raise RuntimeError(
            f"Portal NF-e respondeu HTTP {resposta.status_code}. "
            f"URL final: {resposta.url}. "
            f"Location: {resposta.headers.get('Location', '(não informado)')}"
        )
    if not resposta.text or len(resposta.text) < 500:
        raise RuntimeError(
            f"Resposta do portal vazia ou curta demais ({len(resposta.text)} caracteres). "
            f"URL final: {resposta.url}"
        )
    print(f"Página recebida: HTTP {resposta.status_code} | {resposta.url}")
    return resposta.text


def salvar_atomico(resultado):
    """Evita que o site leia JSON pela metade durante a gravação."""
    ARQUIVO_STATUS.parent.mkdir(parents=True, exist_ok=True)
    temporario = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=ARQUIVO_STATUS.parent,
            prefix=".status-",
            suffix=".tmp",
            delete=False,
        ) as arquivo:
            json.dump(resultado, arquivo, ensure_ascii=False, indent=2)
            arquivo.write("\n")
            temporario = arquivo.name
        os.replace(temporario, ARQUIVO_STATUS)
    finally:
        if temporario and os.path.exists(temporario):
            os.unlink(temporario)


def coletar_status():
    html = baixar_pagina()
    resultado = coletar_status_html(html)
    salvar_atomico(resultado)
    print(
        f"Status salvo: {resultado['atualizado_em']} "
        f"({len(resultado['nfe'])} autorizadores)"
    )


if __name__ == "__main__":
    coletar_status()
