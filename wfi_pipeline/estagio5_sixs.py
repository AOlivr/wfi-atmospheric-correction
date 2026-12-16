import warnings
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd
import rasterio
from Py6S import (
    AeroProfile,
    AtmosCorr,
    AtmosProfile,
    Geometry,
    SixS,
    Wavelength,
)

from .config import (
    ARQUIVOS_SRF,
    EARTHDATA_PASS,
    EARTHDATA_USER,
    HORARIO_PADRAO_UTC,
    MAPEAMENTO_COLUNAS_SRF,
    PASTA_TRABALHO,
    PULAR_SR_EXISTENTE,
)
from .estagio4_merra2 import ColetorAotMerra2
from .utils_metadados import obter_datetime_utc_cena, obter_geometria_cena_wgs84


def _identificar_satelite_srf(nome_arquivo: str) -> str:
    upper = nome_arquivo.upper()
    if any(tag in upper for tag in ("CBERS4A", "CBERS_4A", "CBERS-4A", "CB4A")):
        return "CBERS_4A"
    if any(tag in upper for tag in ("CBERS4", "CBERS_4", "CBERS-4", "CB4")):
        return "CBERS_4"
    if any(tag in upper for tag in ("AMAZONIA1", "AMAZONIA_1", "AMAZONIA-1", "AMZ1")):
        return "AMAZONIA_1"
    raise ValueError(f"Não foi possível identificar o satélite no arquivo: {nome_arquivo}")


def _converter_serie_float(serie: pd.Series) -> pd.Series:
    if np.issubdtype(serie.dtype, np.number):
        return serie.astype("float64")
    limpa = (
        serie.astype(str)
        .str.replace("\u00a0", "", regex=False)
        .str.replace(",", ".", regex=False)
        .str.strip()
    )
    return pd.to_numeric(limpa, errors="coerce")


def carregar_arquivo_srf(caminho_srf: Path, margem_nm: float = 10.0) -> list:
    caminho_srf = Path(caminho_srf)
    if not caminho_srf.exists():
        raise FileNotFoundError(f"Arquivo SRF não encontrado: {caminho_srf}")

    df = pd.read_excel(caminho_srf) if caminho_srf.suffix.lower() in (".xlsx", ".xls") else pd.read_csv(caminho_srf, sep=None, engine="python")
    df.columns = [str(c).strip() for c in df.columns]

    col_wl = next(
        (c for c in df.columns if any(k in c.lower() for k in ("wavelength", "wave")) or c.lower() in ("wl", "nm", "lambda")),
        df.columns[0],
    )
    df[col_wl] = _converter_serie_float(df[col_wl])
    df = df.dropna(subset=[col_wl]).sort_values(col_wl)

    wl_nm_orig = df[col_wl].to_numpy(dtype="float64")
    if np.nanmax(wl_nm_orig) < 10.0:
        wl_nm_orig *= 1000.0

    mapa_colunas_lower = {c.lower(): c for c in df.columns}
    bandas_srf = []

    for nome_banda, col_srf in MAPEAMENTO_COLUNAS_SRF:
        col_real = mapa_colunas_lower.get(col_srf.lower())
        if col_real is None:
            raise ValueError(f"Coluna '{col_srf}' ausente em {caminho_srf}.")

        srf_orig = np.clip(_converter_serie_float(df[col_real]).fillna(0.0).to_numpy(dtype="float64"), 0.0, None)
        ativos = np.flatnonzero(srf_orig > 0.0)
        if ativos.size == 0:
            raise ValueError(f"Valores de SRF zerados para '{col_real}' em {caminho_srf}")

        wl_min_nm = max(float(wl_nm_orig.min()), float(wl_nm_orig[ativos[0]]) - margem_nm)
        wl_max_nm = min(float(wl_nm_orig.max()), float(wl_nm_orig[ativos[-1]]) + margem_nm)

        inicio_2p5_nm = np.ceil(wl_min_nm / 2.5) * 2.5
        fim_2p5_nm = np.floor(wl_max_nm / 2.5) * 2.5
        if fim_2p5_nm <= inicio_2p5_nm:
            inicio_2p5_nm, fim_2p5_nm = float(wl_nm_orig[ativos[0]]), float(wl_nm_orig[ativos[-1]])

        n_pontos = int(round((fim_2p5_nm - inicio_2p5_nm) / 2.5)) + 1
        grade_nm = inicio_2p5_nm + np.arange(n_pontos, dtype="float64") * 2.5
        grade_um = grade_nm / 1000.0

        filtro_2p5 = np.clip(np.interp(grade_nm, wl_nm_orig, srf_orig, left=0.0, right=0.0), 0.0, None)

        bandas_srf.append({
            "nome": nome_banda,
            "coluna_srf": col_real,
            "wl_inicio_um": float(grade_um[0]),
            "wl_fim_um": float(grade_um[-1]),
            "filtro_2p5": filtro_2p5.tolist(),
        })

    return bandas_srf


def simular_banda_sixs(
    dt_utc: datetime,
    lat: float,
    lon: float,
    wl_inicio_um: float,
    wl_fim_um: float,
    filtro_2p5: list,
    aot550: float = 0.15,
    zenite_visada: float = 0.0,
    azimute_visada: float = 0.0,
    altitude_alvo_km: float = 0.0,
    perfil_atmosferico=AtmosProfile.Tropical,
    perfil_aerossol=AeroProfile.Continental,
) -> dict:
    s = SixS()
    geom = Geometry.User()
    dt_utc_str = dt_utc.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    geom.from_time_and_location(lat, lon, dt_utc_str, zenite_visada, azimute_visada)
    s.geometry = geom

    s.atmos_profile = AtmosProfile.PredefinedType(perfil_atmosferico)
    s.aero_profile = AeroProfile.PredefinedType(perfil_aerossol)
    s.aot550 = float(aot550)
    s.visibility = None
    s.altitudes.set_sensor_satellite_level()
    s.altitudes.set_target_custom_altitude(float(altitude_alvo_km))
    s.wavelength = Wavelength(wl_inicio_um, wl_fim_um, filtro_2p5)
    s.atmos_corr = AtmosCorr.AtmosCorrLambertianFromReflectance(0.0)

    s.run()

    xa, xb, xc = float(s.outputs.coef_xa), float(s.outputs.coef_xb), float(s.outputs.coef_xc)
    app_rad, app_refl = float(s.outputs.apparent_radiance), float(s.outputs.apparent_reflectance)

    if not np.all(np.isfinite([xa, xb, xc, app_rad, app_refl])) or app_rad <= 0 or app_refl <= 0:
        raise ValueError(f"Saídas inválidas do 6S: xa={xa}, xb={xb}, xc={xc}")

    return {
        "xa": xa,
        "xb": xb,
        "xc": xc,
        "rad_por_refl": app_rad / app_refl,
        "zenite_solar": float(geom.solar_z),
        "azimute_solar": float(geom.solar_a),
    }


def _converter_toa_para_sr(refl_toa: np.ndarray, params: dict) -> np.ndarray:
    lt = refl_toa * params["rad_por_refl"]
    y = params["xa"] * lt - params["xb"]
    denominador = 1.0 + params["xc"] * y
    if np.any(~np.isfinite(denominador)) or np.any(np.abs(denominador) < 1e-12):
        raise ValueError("Denominador numericamente instável na conversão TOA -> SR.")
    return y / denominador


def _ler_banda_toa(src, idx: int):
    banda_bruta = src.read(idx)
    mascara = src.read_masks(idx) > 0
    bruta = banda_bruta.astype("float64")

    validos = mascara & np.isfinite(bruta)
    if src.nodata is not None:
        validos &= ~np.isnan(bruta) if np.isnan(src.nodata) else (bruta != src.nodata)

    escala, offset = float(src.scales[idx - 1]), float(src.offsets[idx - 1])
    toa = bruta * escala + offset
    validos &= np.isfinite(toa)
    return toa, validos, escala, offset


def sr_reflectance(
    pasta_trabalho: str | Path = PASTA_TRABALHO,
    pasta_saida: str | Path | None = None,
    earthdata_user: str | None = None,
    earthdata_pass: str | None = None,
    arquivos_srf: dict = ARQUIVOS_SRF,
    aot_padrao: float = 0.15,
    salvar_recortes_merra2: bool = True,
    manter_nc4_bruto: bool = False,
    altitude_alvo_km: float = 0.0,
    zenite_visada: float = 0.0,
    azimute_visada: float = 0.0,
    intervalo_clip: tuple | None = None,
    pular_existentes: bool = PULAR_SR_EXISTENTE,
) -> pd.DataFrame | None:
    """
    Consulta automaticamente o AOT550 (MERRA-2) e aplica a correção atmosférica
    via Py6S nos arquivos terminados em *_STACK_TOA.tif da pasta informada,
    salvando os produtos em pasta_trabalho / 'Output_SR'.
    """
    print("\n--- [ESTÁGIO 4/5] Correção Atmosférica (6S / Py6S) ---")
    pasta_entrada = Path(pasta_trabalho)
    pasta_destino = Path(pasta_saida) if pasta_saida is not None else (pasta_entrada / "Output_SR")
    pasta_destino.mkdir(parents=True, exist_ok=True)

    usuario = earthdata_user or EARTHDATA_USER
    senha = earthdata_pass or EARTHDATA_PASS

    tifs_toa = sorted(pasta_entrada.glob("*_STACK_TOA.tif"))
    total = len(tifs_toa)
    if total == 0:
        print(f"Nenhum arquivo *_STACK_TOA.tif encontrado em {pasta_entrada}")
        return None

    cache_srf, registros_log = {}, []
    coletor_merra2 = ColetorAotMerra2(
        usuario=usuario,
        senha=senha,
        pasta_cache=pasta_destino / "_cache_merra2",
        manter_nc4_bruto=manter_nc4_bruto,
    )

    try:
        for i, caminho_tif in enumerate(tifs_toa, start=1):
            nome_saida = caminho_tif.stem.replace("_TOA", "") + "_SR_6S.tif"
            caminho_saida = pasta_destino / nome_saida

            if pular_existentes and caminho_saida.exists():
                print(f"[{i}/{total}] Pulando (já existe): {nome_saida}")
                continue

            linha_log = {
                "arquivo_entrada": caminho_tif.name,
                "arquivo_saida": nome_saida,
                "status": "ERRO",
                "erro": "",
                "satelite": "",
                "arquivo_srf": "",
                "utc_utilizado": "",
                "fonte_utc": "",
                "utc_merra2": "",
                "aot550": np.nan,
                "aot550_min": np.nan,
                "aot550_max": np.nan,
                "fonte_aot": "",
                "zenite_solar": np.nan,
                "azimute_solar": np.nan,
                "latitude_centro": np.nan,
                "longitude_centro": np.nan,
            }

            try:
                satelite = _identificar_satelite_srf(caminho_tif.name)
                linha_log["satelite"] = satelite

                if satelite not in cache_srf:
                    cache_srf[satelite] = carregar_arquivo_srf(arquivos_srf[satelite])
                bandas_srf = cache_srf[satelite]
                linha_log["arquivo_srf"] = Path(arquivos_srf[satelite]).name

                dt_utc, fonte_utc = obter_datetime_utc_cena(caminho_tif, horario_padrao=HORARIO_PADRAO_UTC)
                linha_log["utc_utilizado"] = dt_utc.isoformat()
                linha_log["fonte_utc"] = fonte_utc

                with rasterio.open(caminho_tif) as src:
                    if src.count != 4:
                        raise ValueError(f"Esperadas 4 bandas, encontradas {src.count}.")

                    toa_b1, validos_b1, escala_b1, offset_b1 = _ler_banda_toa(src, 1)
                    lon, lat, bbox_wgs84 = obter_geometria_cena_wgs84(src, mascara_validos=validos_b1)
                    linha_log["latitude_centro"], linha_log["longitude_centro"] = lat, lon

                    try:
                        caminho_nc = (
                            pasta_destino / f"{caminho_tif.stem.replace('_TOA', '')}_MERRA2_AOT550.nc"
                            if salvar_recortes_merra2 else None
                        )
                        info_aot = coletor_merra2.obter_aot550_cena(dt_utc, bbox_wgs84, caminho_nc)
                        aot_usado = info_aot["aot550"]
                        fonte_aot = info_aot["fonte"]
                        linha_log["utc_merra2"] = info_aot["dt_merra2_utc"]
                        linha_log["aot550_min"] = info_aot["aot550_min"]
                        linha_log["aot550_max"] = info_aot["aot550_max"]
                    except Exception as erro_merra:
                        warnings.warn(f"Falha MERRA-2 ({erro_merra}). Usando fallback={aot_padrao}.", stacklevel=2)
                        aot_usado, fonte_aot = float(aot_padrao), "fallback_padrao"

                    linha_log["aot550"], linha_log["fonte_aot"] = aot_usado, fonte_aot

                    meta = src.meta.copy()
                    meta.update(count=4, dtype="float32", nodata=np.nan, compress="deflate", tiled=True, blockxsize=256, blockysize=256)

                    with rasterio.open(caminho_saida, "w", **meta) as dst:
                        dst.update_tags(
                            PROCESSAMENTO="Correcao atmosferica automatizada via Py6S + MERRA-2",
                            MODELO="6S",
                            SATELITE=satelite,
                            ARQUIVO_SRF=Path(arquivos_srf[satelite]).name,
                            AQUISICAO_UTC=dt_utc.isoformat(),
                            FONTE_UTC=fonte_utc,
                            UTC_MERRA2=linha_log["utc_merra2"],
                            LATITUDE_CENTRO_CENA=lat,
                            LONGITUDE_CENTRO_CENA=lon,
                            AOT550=aot_usado,
                            FONTE_AOT=fonte_aot,
                        )

                        for idx, info_banda in enumerate(bandas_srf, start=1):
                            params = simular_banda_sixs(
                                dt_utc=dt_utc,
                                lat=lat,
                                lon=lon,
                                wl_inicio_um=info_banda["wl_inicio_um"],
                                wl_fim_um=info_banda["wl_fim_um"],
                                filtro_2p5=info_banda["filtro_2p5"],
                                aot550=aot_usado,
                                zenite_visada=zenite_visada,
                                azimute_visada=azimute_visada,
                                altitude_alvo_km=altitude_alvo_km,
                            )

                            if idx == 1:
                                linha_log["zenite_solar"] = params["zenite_solar"]
                                linha_log["azimute_solar"] = params["azimute_solar"]
                                dst.update_tags(ZENITE_SOLAR=params["zenite_solar"], AZIMUTE_SOLAR=params["azimute_solar"])
                                toa, validos, escala, offset = toa_b1, validos_b1, escala_b1, offset_b1
                            else:
                                toa, validos, escala, offset = _ler_banda_toa(src, idx)

                            sr = np.full(toa.shape, np.nan, dtype="float64")
                            if np.any(validos):
                                sr[validos] = _converter_toa_para_sr(toa[validos], params)
                                if intervalo_clip is not None:
                                    sr[validos] = np.clip(sr[validos], intervalo_clip[0], intervalo_clip[1])

                            sr_validos = sr[validos & np.isfinite(sr)]
                            prefixo = info_banda["nome"]
                            linha_log[f"{prefixo}_mediana"] = float(np.median(sr_validos)) if sr_validos.size > 0 else np.nan
                            linha_log[f"{prefixo}_min"] = float(np.min(sr_validos)) if sr_validos.size > 0 else np.nan
                            linha_log[f"{prefixo}_max"] = float(np.max(sr_validos)) if sr_validos.size > 0 else np.nan
                            linha_log[f"{prefixo}_menor_0"] = int(np.sum(validos & (sr < 0)))
                            linha_log[f"{prefixo}_maior_1"] = int(np.sum(validos & (sr > 1)))

                            dst.write(sr.astype("float32"), idx)
                            dst.set_band_description(idx, prefixo)
                            dst.update_tags(
                                idx,
                                BANDA_SRF=info_banda["coluna_srf"],
                                XA=params["xa"],
                                XB=params["xb"],
                                XC=params["xc"],
                                RAD_POR_REFL=params["rad_por_refl"],
                            )

                linha_log["status"] = "OK"
                print(
                    f"[{i}/{total}] OK: {caminho_tif.name} | {satelite} | "
                    f"UTC={dt_utc.strftime('%H:%M:%S')} ({fonte_utc}) | "
                    f"SZA={linha_log['zenite_solar']:.2f}° | AOT={aot_usado:.4f} ({fonte_aot})"
                )

            except Exception as exc:
                linha_log["status"] = "ERRO"
                linha_log["erro"] = str(exc)
                warnings.warn(f"[{i}/{total}] ERRO em {caminho_tif.name}: {exc}", stacklevel=2)

            registros_log.append(linha_log)

    finally:
        coletor_merra2.limpar_cache()

    df_log = pd.DataFrame(registros_log)
    caminho_relatorio = pasta_destino / "relatorio_correcao_sr_6s.csv"
    df_log.to_csv(caminho_relatorio, index=False, encoding="utf-8-sig")
    print(f"\nReflectância de superfície concluída. Relatório salvo em: {caminho_relatorio}")
    return df_log