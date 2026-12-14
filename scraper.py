import json
import ssl
import urllib.request
from datetime import datetime, timezone, timedelta
from bs4 import BeautifulSoup

URL_NFE = "https://" + "www.nfe.fazenda.gov.br/portal/disponibilidade.aspx"

def coletar_status():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    req = urllib.request.Request(
        URL_NFE,
        headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
    )
    html = urllib.request.urlopen(req, timeout=20, context=ctx).read().decode('utf-8', errors='ignore')
    soup = BeautifulSoup(html, 'html.parser')
    
    tabela = soup.find('table', {'class': 'tabelaListagemDados'})
    dados = {}
    
    if tabela:
        linhas = tabela.find_all('tr')[1:]
        for linha in linhas:
            colunas = linha.find_all('td')
            if len(colunas) >= 6:
                autorizador = colunas[0].get_text(strip=True)
                img = colunas[5].find('img')
                src = img['src'].lower() if img and img.has_attr('src') else ''
                
                if 'verde' in src:
                    status = 'verde'
                elif 'amarela' in src:
                    status = 'amarelo'
                else:
                    status = 'vermelho'
                    
                dados[autorizador] = status

    fuso_br = timezone(timedelta(hours=-3))
    agora = datetime.now(fuso_br).strftime('%d/%m/%Y %H:%M:%S')
    
    resultado = {
        "atualizado_em": agora,
        "nfe": dados
    }
    
    with open("status.json", "w", encoding="utf-8") as f:
        json.dump(resultado, f, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    coletar_status()
