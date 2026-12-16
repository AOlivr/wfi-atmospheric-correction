import gc
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import rasterio
from rasterio.warp import transform
from rasterio.windows import Window
from tqdm import tqdm

from .config import (
    ACC,
    CASAS_DECIMAIS_TOA,
    COMPRESSAO_TOA,
    ESUN,
    HORARIO_PADRAO_UTC,
    NIVEL_ZLIB,
    NODATA_ENTRADA,
    NODATA_SAIDA,
    ORDEM_BANDAS,
    PASTA_TRABALHO,
    PULAR_TOA_EXISTENTE,
    REGEX_STACK,
    TAMANHO_BLOCO,
)
from .utils_metadados import obter_datetime_utc_cena


def _dia_juliano(dt: datetime) -> int:
    return dt.timetuple().tm_yday


def _distancia_terra_sol(doy: int) -> float:
    g = 2 * np.pi * (doy - 1) / 365.0
    return (1.00011 + 0.034221 * np.cos(g) + 0.00128 * np.sin(g) +
            0.000719 * np.cos(2 * g) + 0.000077 * np.sin(2 * g))


def _declinacao_solar(doy: int) -> float:
    return 0.409 * np.sin(2 * np.pi * (doy - 80) / 365.0)


def _cosseno_zenital_solar(lat: np.ndarray, lon: np.ndarray, dt_utc: datetime) -> np.ndarray:
    dt_naive = dt_utc.astimezone(timezone.utc).replace(tzinfo=None)
    doy = _dia_juliano(dt_naive)
    delta = _declinacao_solar(doy)
    lat_rad = np.deg2rad(lat)

    hora_decimal = dt_naive.hour + dt_naive.minute / 60.0 + dt_naive.second / 3600.0
    b = 2 * np.pi * (doy - 81) / 364.0
    equacao_tempo = 9.87 * np.sin(2 * b) - 7.53 * np.cos(b) - 1.5 * np.sin(b)

    correcao_tempo = equacao_tempo + 4.0 * lon
    hora_solar = hora_decimal + correcao_tempo / 60.0
    angulo_horario = np.deg2rad(15.0 * (hora_solar - 12.0))

    cos_theta = np.sin(lat_rad) * np.sin(delta) + np.cos(lat_rad) * np.cos(delta) * np.cos(angulo_horario)
    return np.clip(cos_theta, 0.001, 1.0)


def _calcular_bloco_toa(bloco_dn, acc_banda, esun_banda, d_ua, cos_theta, mascara_nodata):
    radiancia = bloco_dn.astype(np.float32) * np.float32(acc_banda)
    validos = (~mascara_nodata) & np.isfinite(radiancia) & (radiancia > 0) & (cos_theta > 0.001)

    saida = np.full(radiancia.shape, np.nan, dtype=np.float32)
    if np.any(validos):
        fator = np.pi * (d_ua ** 2) / esun_banda
        saida[validos] = fator * radiancia[validos] / cos_theta[validos]

    saida = np.where(np.isfinite(saida), np.clip(saida, 0.0, 1.5), np.nan)
    return np.around(saida, decimals=CASAS_DECIMAIS_TOA).astype(np.float32)


def _processar_cena_toa(caminho_stack: Path, dt_utc: datetime, sat: str, pasta_saida: Path, pular_existentes: bool) -> Path | None:
    caminho_saida = pasta_saida / f"{caminho_stack.stem}_TOA.tif"
    if pular_existentes and caminho_saida.exists():
        return caminho_saida

    accs = ACC.get(sat)
    if accs is None:
        return None

    esun = ESUN[sat]
    doy = _dia_juliano(dt_utc)
    d_ua = _distancia_terra_sol(doy)

    with rasterio.open(caminho_stack) as src:
        altura, largura = src.height, src.width
        num_bandas = src.count

        perfil = src.profile.copy()
        perfil.update(
            dtype="float32", nodata=NODATA_SAIDA, compress=COMPRESSAO_TOA,
            predictor=3, zlevel=NIVEL_ZLIB, tiled=True, blockxsize=512, blockysize=512, count=num_bandas
        )

        with rasterio.open(caminho_saida, "w", **perfil) as dst:
            for i, papel in enumerate(ORDEM_BANDAS[:num_bandas]):
                dst.set_band_description(i + 1, papel)

            for row0 in range(0, altura, TAMANHO_BLOCO):
                bh = min(TAMANHO_BLOCO, altura - row0)
                for col0 in range(0, largura, TAMANHO_BLOCO):
                    bw = min(TAMANHO_BLOCO, largura - col0)
                    janela = Window(col_off=col0, row_off=row0, width=bw, height=bh)

                    bloco = src.read(window=janela).astype(np.float32)
                    mascara_nodata = np.all(bloco == NODATA_ENTRADA, axis=0)

                    rows = np.arange(row0, row0 + bh)
                    cols = np.arange(col0, col0 + bw)
                    rows_g, cols_g = np.meshgrid(rows, cols, indexing="ij")

                    xs, ys = rasterio.transform.xy(src.transform, rows_g, cols_g, offset="center")
                    xs, ys = np.asarray(xs, dtype=np.float64), np.asarray(ys, dtype=np.float64)

                    if src.crs.is_geographic:
                        lat, lon = ys, xs
                    else:
                        lon_f, lat_f = transform(src.crs, "EPSG:4326", xs.ravel(), ys.ravel())
                        lon = np.asarray(lon_f, dtype=np.float64).reshape(bh, bw)
                        lat = np.asarray(lat_f, dtype=np.float64).reshape(bh, bw)

                    cos_theta = _cosseno_zenital_solar(lat, lon, dt_utc)
                    bloco_saida = np.empty((num_bandas, bh, bw), dtype=np.float32)

                    for b in range(num_bandas):
                        if b >= len(accs):
                            bloco_saida[b] = np.where(mascara_nodata, np.nan, bloco[b])
                            continue
                        bloco_saida[b] = _calcular_bloco_toa(bloco[b], accs[b], esun[b], d_ua, cos_theta, mascara_nodata)

                    dst.write(bloco_saida, window=janela)
                    del bloco, mascara_nodata, xs, ys, lat, lon, cos_theta, bloco_saida

    return caminho_saida


def toa_reflectance(
    pasta_trabalho: str | Path = PASTA_TRABALHO,
    pular_existentes: bool = PULAR_TOA_EXISTENTE,
) -> list[Path]:
    """
    Converte todos os arquivos *_STACK.tif (em DN) da pasta informada
    para reflectância no topo da atmosfera (*_STACK_TOA.tif).
    """
    print("\n--- [ESTÁGIO 3/5] Conversão radiométrica DN -> Reflectância TOA ---")
    pasta = Path(pasta_trabalho)
    stacks = sorted(pasta.glob("*_STACK.tif"))
    saidas_toa = []

    for caminho_stack in tqdm(stacks, desc="Convertendo para TOA"):
        ms = REGEX_STACK.match(caminho_stack.name)
        if not ms:
            continue
        sat = ms.group("sat").upper()
        dt_utc, _ = obter_datetime_utc_cena(caminho_stack, horario_padrao=HORARIO_PADRAO_UTC)

        try:
            arq_toa = _processar_cena_toa(caminho_stack, dt_utc, sat, pasta, pular_existentes)
            if arq_toa:
                saidas_toa.append(arq_toa)
        except Exception as e:
            print(f"[ERRO] Falha ao converter {caminho_stack.name} para TOA: {e}")
        finally:
            gc.collect()

    print("Conversão para reflectância TOA concluída!")
    return saidas_toa