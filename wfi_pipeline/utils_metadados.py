import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
from pyproj import Transformer
from rasterio.warp import transform_bounds

from .config import HORARIO_PADRAO_UTC, REGEX_CENA_TIF, REGEX_XML


def _remover_namespace(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def ler_horario_centro_xml(caminho_xml: Path) -> datetime | None:
    try:
        tree = ET.parse(caminho_xml)
    except (ET.ParseError, OSError):
        return None
    for elem in tree.getroot().iter():
        if _remover_namespace(elem.tag).lower() == "center" and elem.text:
            try:
                dt = datetime.fromisoformat(elem.text.strip())
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                else:
                    dt = dt.astimezone(timezone.utc)
                return dt
            except ValueError:
                return None
    return None


def obter_datetime_utc_cena(caminho_tif: Path, horario_padrao: str = HORARIO_PADRAO_UTC) -> tuple[datetime, str]:
    m = REGEX_CENA_TIF.match(caminho_tif.name)
    if m:
        chave_alvo = (
            m.group("sat").upper(),
            m.group("date"),
            m.group("path"),
            m.group("row"),
            m.group("level").upper(),
        )
        data_str = m.group("date")

        for f in sorted(caminho_tif.parent.iterdir()):
            if not f.is_file() or f.suffix.lower() != ".xml":
                continue
            mx = REGEX_XML.match(f.name)
            if mx:
                chave_xml = (
                    mx.group("sat").upper(),
                    mx.group("date"),
                    mx.group("path"),
                    mx.group("row"),
                    mx.group("level").upper(),
                )
                if chave_xml == chave_alvo:
                    dt_xml = ler_horario_centro_xml(f)
                    if dt_xml is not None:
                        return dt_xml, f"xml:{f.name}"
    else:
        match_data = re.search(r"(\d{8})", caminho_tif.stem)
        if not match_data:
            raise ValueError(f"Não foi possível extrair a data YYYYMMDD de: {caminho_tif.name}")
        data_str = match_data.group(1)

    dt_fallback = datetime.strptime(
        f"{data_str[:4]}-{data_str[4:6]}-{data_str[6:8]} {horario_padrao}",
        "%Y-%m-%d %H:%M:%S",
    ).replace(tzinfo=timezone.utc)
    return dt_fallback, "fallback_padrao"


def obter_geometria_cena_wgs84(src, mascara_validos: np.ndarray = None) -> tuple[float, float, tuple]:
    if src.crs is None:
        raise ValueError("O raster não possui sistema de referência espacial (CRS) definido.")

    if mascara_validos is not None and np.any(mascara_validos):
        rows, cols = np.where(mascara_validos)
        r_min, r_max = rows.min(), rows.max()
        c_min, c_max = cols.min(), cols.max()
        x_min, y_max = src.xy(r_min, c_min, offset="ul")
        x_max, y_min = src.xy(r_max, c_max, offset="lr")
    else:
        x_min, y_min, x_max, y_max = (
            src.bounds.left,
            src.bounds.bottom,
            src.bounds.right,
            src.bounds.top,
        )

    cx = (x_min + x_max) / 2.0
    cy = (y_min + y_max) / 2.0

    if not src.crs.is_geographic:
        lon, lat = Transformer.from_crs(src.crs, "EPSG:4326", always_xy=True).transform(cx, cy)
        lon_min, lat_min, lon_max, lat_max = transform_bounds(
            src.crs, "EPSG:4326", x_min, y_min, x_max, y_max
        )
    else:
        lon, lat = cx, cy
        lon_min, lat_min, lon_max, lat_max = x_min, y_min, x_max, y_max

    if not np.isfinite(lon) or not np.isfinite(lat) or not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError(f"Coordenadas centrais inválidas: lon={lon}, lat={lat}")

    return float(lon), float(lat), (float(lon_min), float(lat_min), float(lon_max), float(lat_max))