import os
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import requests
import rasterio
import xarray as xr

from .config import EARTHDATA_PASS, EARTHDATA_USER, HORARIO_PADRAO_UTC, PASTA_TRABALHO
from .utils_metadados import obter_datetime_utc_cena, obter_geometria_cena_wgs84


class ColetorAotMerra2:
    """
    Consulta e recorta dados horários de AOT550 (M2T1NXAER v5.12.4) do NASA Earthdata,
    mantendo cache diário durante o lote para evitar downloads repetidos na mesma data.
    """
    def __init__(self, usuario: str, senha: str, pasta_cache: Path, manter_nc4_bruto: bool = False):
        self.usuario = usuario
        self.senha = senha
        self.pasta_cache = Path(pasta_cache)
        self.pasta_cache.mkdir(parents=True, exist_ok=True)
        self.manter_nc4_bruto = manter_nc4_bruto
        self._arquivos_diarios: dict[str, Path] = {}

    def _obter_granulo_diario(self, data_iso: str) -> Path:
        if data_iso in self._arquivos_diarios and self._arquivos_diarios[data_iso].exists():
            return self._arquivos_diarios[data_iso]

        data_compacta = data_iso.replace("-", "")
        nc4_local = self.pasta_cache / f"_cache_MERRA2_{data_compacta}.nc4"

        if not nc4_local.exists():
            url_cmr = "https://cmr.earthdata.nasa.gov/search/granules.json"
            params = {
                "short_name": "M2T1NXAER",
                "version": "5.12.4",
                "temporal": f"{data_iso}T00:00:00Z,{data_iso}T23:59:59Z",
            }
            resp = requests.get(url_cmr, params=params, timeout=60)
            resp.raise_for_status()
            entradas = resp.json().get("feed", {}).get("entry", [])
            if not entradas:
                raise RuntimeError(f"Nenhum dado MERRA-2 (M2T1NXAER) encontrado para {data_iso}.")

            url_nc = next(
                link["href"] for link in entradas[0]["links"]
                if link["href"].endswith(".nc4") and link["href"].startswith("https://")
            )
            print("\n--- [ESTÁGIO 5/5] Acesso MERRA-2 ---")
            print(f"   -> Baixando grânulo MERRA-2: {os.path.basename(url_nc)}...")

            with requests.Session() as sessao:
                sessao.auth = (self.usuario, self.senha)
                r1 = sessao.get(url_nc, allow_redirects=True, timeout=180)
                if r1.status_code == 401:
                    r1 = sessao.get(r1.url, auth=(self.usuario, self.senha), timeout=180)
                r1.raise_for_status()
                with open(nc4_local, "wb") as f:
                    f.write(r1.content)

        self._arquivos_diarios[data_iso] = nc4_local
        return nc4_local

    def obter_aot550_cena(
        self,
        dt_utc: datetime,
        bbox_wgs84: tuple[float, float, float, float],
        caminho_salvar_recorte: Path | None = None,
    ) -> dict:
        lon_min, lat_min, lon_max, lat_max = bbox_wgs84
        dt_naive = dt_utc.astimezone(timezone.utc).replace(tzinfo=None)
        data_iso = dt_naive.strftime("%Y-%m-%d")
        horario_alvo = dt_naive.strftime("%Y-%m-%dT%H:%M:%S")

        caminho_nc4 = self._obter_granulo_diario(data_iso)

        with xr.open_dataset(caminho_nc4) as ds:
            aot_horario = ds["TOTEXTTAU"].sel(time=horario_alvo, method="nearest")
            aot_recorte = aot_horario.sel(lon=slice(lon_min, lon_max), lat=slice(lat_min, lat_max))

            if aot_recorte.size == 0:
                c_lon = (lon_min + lon_max) / 2.0
                c_lat = (lat_min + lat_max) / 2.0
                aot_recorte = aot_horario.sel(lon=c_lon, lat=c_lat, method="nearest")

            aot_medio = float(aot_recorte.mean().values)
            aot_min = float(aot_recorte.min().values)
            aot_max = float(aot_recorte.max().values)
            dt_merra_str = str(aot_recorte.time.values)[:19]

            if caminho_salvar_recorte is not None:
                aot_recorte.to_netcdf(caminho_salvar_recorte)

        if not np.isfinite(aot_medio) or aot_medio < 0:
            raise ValueError(f"Valor inválido de AOT550 obtido do MERRA-2: {aot_medio}")

        return {
            "aot550": round(aot_medio, 4),
            "aot550_min": round(aot_min, 4),
            "aot550_max": round(aot_max, 4),
            "dt_merra2_utc": dt_merra_str,
            "fonte": "MERRA2_M2T1NXAER",
        }

    def limpar_cache(self):
        if not self.manter_nc4_bruto:
            for caminho in self._arquivos_diarios.values():
                if caminho.exists():
                    try:
                        caminho.unlink()
                    except OSError:
                        pass
        self._arquivos_diarios.clear()


def consultar_aot_pasta(
    pasta_trabalho: str | Path = PASTA_TRABALHO,
    earthdata_user: str | None = None,
    earthdata_pass: str | None = None,
    salvar_recortes: bool = True,
) -> list[dict]:
    """
    Localiza dinamicamente todos os arquivos terminados em *_STACK_TOA.tif na pasta
    informada e extrai o AOT550 correspondente no MERRA-2.
    """
    pasta = Path(pasta_trabalho)
    arquivos_toa = sorted(pasta.glob("*_STACK_TOA.tif"))

    if not arquivos_toa:
        raise FileNotFoundError(f"Nenhum arquivo terminando em '_STACK_TOA.tif' foi encontrado em: {pasta}")

    usuario = earthdata_user or EARTHDATA_USER
    senha = earthdata_pass or EARTHDATA_PASS

    coletor = ColetorAotMerra2(
        usuario=usuario,
        senha=senha,
        pasta_cache=pasta / "_cache_merra2",
        manter_nc4_bruto=False,
    )

    resultados = []
    try:
        for caminho_tif in arquivos_toa:
            dt_utc, fonte_utc = obter_datetime_utc_cena(caminho_tif, horario_padrao=HORARIO_PADRAO_UTC)
            with rasterio.open(caminho_tif) as src:
                _, _, bbox_wgs84 = obter_geometria_cena_wgs84(src)

            nc_saida = (
                caminho_tif.with_name(f"{caminho_tif.stem.replace('_TOA', '')}_MERRA2_AOT550.nc")
                if salvar_recortes
                else None
            )

            info = coletor.obter_aot550_cena(dt_utc, bbox_wgs84, caminho_salvar_recorte=nc_saida)
            info["arquivo"] = caminho_tif.name
            info["utc_cena"] = dt_utc.isoformat()
            info["fonte_utc"] = fonte_utc
            resultados.append(info)
            print(f"[OK] {caminho_tif.name} -> AOT550={info['aot550']} (MERRA-2: {info['dt_merra2_utc']})")
    finally:
        coletor.limpar_cache()

    return resultados