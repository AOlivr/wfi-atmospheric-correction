import os
from collections import defaultdict
from pathlib import Path

from .config import (
    MAPEAMENTO_BANDAS_SATELITE,
    PASTA_TRABALHO,
    REGEX_BANDA_INDIVIDUAL,
    REGEX_STACK,
)


def cleaning(pasta_trabalho: str | Path = PASTA_TRABALHO, simulacao: bool = False) -> int:
    """
    Remove os arquivos .tif de bandas individuais da pasta caso o respectivo
    *_STACK.tif já exista, preservando os arquivos .xml.
    """
    print("\n--- [ESTÁGIO 2/5] Limpeza das bandas individuais ---")
    pasta = Path(pasta_trabalho)
    stacks, bandas = {}, defaultdict(dict)

    for nome_arq in os.listdir(pasta):
        if not nome_arq.lower().endswith(".tif"):
            continue
        caminho_completo = pasta / nome_arq
        ms = REGEX_STACK.match(nome_arq)
        if ms:
            chave = (ms.group("sat").upper(), ms.group("date"), ms.group("path"), ms.group("row"), ms.group("level"))
            stacks[chave] = caminho_completo
            continue
        mb = REGEX_BANDA_INDIVIDUAL.match(nome_arq)
        if mb:
            sat = mb.group("sat").upper()
            if sat not in MAPEAMENTO_BANDAS_SATELITE:
                continue
            papel = MAPEAMENTO_BANDAS_SATELITE[sat].get(int(mb.group("band")))
            if papel is None:
                continue
            chave = (sat, mb.group("date"), mb.group("path"), mb.group("row"), mb.group("level"))
            bandas[chave][papel] = caminho_completo

    removidos = 0
    for chave in stacks:
        mapa_bandas = bandas.get(chave)
        if not mapa_bandas:
            continue
        for caminho_banda in mapa_bandas.values():
            if not simulacao:
                try:
                    caminho_banda.unlink()
                    removidos += 1
                except OSError:
                    pass

    print(f"Limpeza concluída. Total de arquivos individuais removidos: {removidos}")
    return removidos