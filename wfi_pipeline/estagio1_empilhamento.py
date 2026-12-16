import os
from collections import defaultdict
from pathlib import Path
import numpy as np
import rasterio
from tqdm import tqdm

from .config import (
    MAPEAMENTO_BANDAS_SATELITE,
    NODATA_ENTRADA,
    ORDEM_BANDAS,
    PASTA_TRABALHO,
    REGEX_BANDA_INDIVIDUAL,
    SOBRESCREVER_STACK,
    TIPO_DADO_STACK,
)


def stacking(pasta_trabalho: str | Path = PASTA_TRABALHO, sobrescrever: bool = SOBRESCREVER_STACK) -> list[Path]:
    """
    Agrupa as bandas individuais (Blue, Green, Red, NIR) na pasta informada
    e gera arquivos multipágina *_STACK.tif.
    """
    print("\n--- [ESTÁGIO 1/5] Empilhamento espectral das bandas ---")
    pasta = Path(pasta_trabalho)
    grupos = defaultdict(dict)

    for nome_arq in os.listdir(pasta):
        if not nome_arq.lower().endswith(".tif") or "_STACK" in nome_arq.upper():
            continue
        m = REGEX_BANDA_INDIVIDUAL.match(nome_arq)
        if not m:
            continue
        sat = m.group("sat").upper()
        if sat not in MAPEAMENTO_BANDAS_SATELITE:
            continue
        indice_banda = MAPEAMENTO_BANDAS_SATELITE[sat].get(int(m.group("band")))
        if indice_banda is None:
            continue
        chave = (sat, m.group("date"), m.group("path"), m.group("row"), m.group("level"))
        grupos[chave][indice_banda] = pasta / nome_arq

    criados, pulados, incompletos = 0, 0, 0
    stacks_gerados = []

    for chave, mapa_bandas in tqdm(grupos.items(), desc="Criando Stacks"):
        sat, data, path, row, level = chave
        if set(mapa_bandas.keys()) != {0, 1, 2, 3}:
            incompletos += 1
            continue

        arquivos = [mapa_bandas[i] for i in range(4)]
        caminho_saida = pasta / f"{sat}_{data}_{path}_{row}_{level}_STACK.tif"

        if caminho_saida.exists() and not sobrescrever:
            if caminho_saida.stat().st_mtime >= max(f.stat().st_mtime for f in arquivos):
                pulados += 1
                stacks_gerados.append(caminho_saida)
                continue

        arrays = []
        perfil = None
        for fp in arquivos:
            with rasterio.open(fp) as src:
                arrays.append(src.read(1))
                if perfil is None:
                    perfil = src.profile.copy()

        stack = np.stack(arrays, axis=0)
        invalidos = np.any(stack == NODATA_ENTRADA, axis=0) | (np.sum(stack == 0, axis=0) >= 2)
        stack[:, invalidos] = NODATA_ENTRADA
        stack = stack.astype(TIPO_DADO_STACK)

        perfil.update(count=4, dtype=TIPO_DADO_STACK, nodata=NODATA_ENTRADA, compress="lzw")

        with rasterio.open(caminho_saida, "w", **perfil) as dst:
            dst.write(stack)
            for idx, papel in enumerate(ORDEM_BANDAS):
                dst.set_band_description(idx + 1, papel)

        criados += 1
        stacks_gerados.append(caminho_saida)

    print(f"Empilhamento concluído. Criados: {criados} | Pulados: {pulados} | Incompletos: {incompletos}")
    return stacks_gerados