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
import urllib.request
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
    requisicao = urllib.request.Request(
        URL_NFE,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; OVERCLOUD-SEFAZ-Monitor/1.0)",
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "pt-BR,pt;q=0.9",
        },
    )
    # Mantém a validação padrão de certificado TLS/SSL.
    # Usa o bundle CA atualizado do certifi no runner do GitHub Actions.
    # A validação TLS permanece habilitada; nunca desative check_hostname/verify_mode.
    # O workflow pode fornecer uma cadeia CA adicional validada a partir da
    # cadeia oficial Let's Encrypt Root YR cross-signed by ISRG Root X1.
    # A validação TLS e hostname continuam habilitadas.
    ca_bundle = os.environ.get("OVERCLOUD_CA_BUNDLE", certifi.where())
    contexto = ssl.create_default_context(cafile=ca_bundle)
    with urllib.request.urlopen(requisicao, timeout=30, context=contexto) as resposta:
        if resposta.status != 200:
            raise RuntimeError(f"Portal NF-e respondeu HTTP {resposta.status}")
        conteudo = resposta.read()
        charset = resposta.headers.get_content_charset() or "utf-8"
    return conteudo.decode(charset, errors="replace")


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
