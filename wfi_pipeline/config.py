import os
import re
from pathlib import Path
import numpy as np
import pyproj
import rasterio

# Corrige o caminho do banco de dados PROJ antes de operações geoespaciais
os.environ["PROJ_DATA"] = pyproj.datadir.get_data_dir()
os.environ["PROJ_LIB"] = pyproj.datadir.get_data_dir()

_rio_proj = os.path.join(os.path.dirname(rasterio.__file__), "proj_data")
if os.path.exists(_rio_proj):
    os.environ["PROJ_LIB"] = _rio_proj
    os.environ["PROJ_DATA"] = _rio_proj
    rasterio.env.set_proj_data_search_path(_rio_proj)

# Caminho padrão de trabalho (o usuário pode sobrescrever ao chamar cada função)
PASTA_TRABALHO = Path(r"C:\Users\Tassio\Downloads\Py6s")

# Localiza automaticamente a pasta SRF embutida dentro do pacote
PASTA_PACOTE = Path(__file__).resolve().parent
PASTA_SRF = PASTA_PACOTE / "SRF"

# Credenciais NASA Earthdata (definidas via variáveis de ambiente ou passadas na função sr_reflectance)
EARTHDATA_USER = os.getenv("EARTHDATA_USER", "")
EARTHDATA_PASS = os.getenv("EARTHDATA_PASS", "")

# Parâmetros gerais de controle
NODATA_ENTRADA = -9999
NODATA_SAIDA = np.nan
TIPO_DADO_STACK = "int16"
SOBRESCREVER_STACK = False
PULAR_TOA_EXISTENTE = True
PULAR_SR_EXISTENTE = False
HORARIO_PADRAO_UTC = "13:55:00"  # Fallback caso o horário UTC não seja encontrado no .xml

# Otimizações de processamento em blocos e compressão
TAMANHO_BLOCO = 1024
COMPRESSAO_TOA = "DEFLATE"
NIVEL_ZLIB = 9
CASAS_DECIMAIS_TOA = 3

# Ordem padronizada das bandas
ORDEM_BANDAS = ["blue", "green", "red", "nir"]

MAPEAMENTO_BANDAS_SATELITE = {
    "CBERS_4A_WFI":   {13: 0, 14: 1, 15: 2, 16: 3},
    "CBERS_4_AWFI":   {13: 0, 14: 1, 15: 2, 16: 3},
    "AMAZONIA_1_WFI": {1: 0, 2: 1, 3: 2, 4: 3},
}

ESUN = {
    "CBERS_4A_WFI":   [1952, 1852, 1545, 1098],
    "CBERS_4_AWFI":   [1952, 1852, 1545, 1098],
    "AMAZONIA_1_WFI": [1952, 1852, 1545, 1098],
}  # Valores obtidos de https://www.mdpi.com/2072-4292/8/5/405

ACC = {
    "CBERS_4A_WFI":   [0.245, 0.287, 0.264, 0.211],
    "CBERS_4_AWFI":   [0.235, 0.267, 0.218, 0.189],
    "AMAZONIA_1_WFI": [0.240, 0.310, 0.214, 0.185],
}  # Valores definidos com base em análises dos metadados

ARQUIVOS_SRF = {
    "CBERS_4": PASTA_SRF / "CBERS_4_WFI_srf.xlsx",
    "CBERS_4A": PASTA_SRF / "CBERS_4A_WFI_srf.xlsx",
    "AMAZONIA_1": PASTA_SRF / "AMAZONIA_1_WFI_srf_left.xlsx",
}

MAPEAMENTO_COLUNAS_SRF = [
    ("blue", "blue"),
    ("green", "green"),
    ("red", "red"),
    ("nir", "nir"),
]

# Expressões regulares compartilhadas
REGEX_BANDA_INDIVIDUAL = re.compile(
    r"^(?P<sat>CBERS_4A_WFI|CBERS_4_AWFI|AMAZONIA_1_WFI)"
    r"_(?P<date>\d{8})_(?P<path>\d{3})_(?P<row>\d{3})_(?P<level>L\d)_BAND(?P<band>\d+)\.tif$",
    re.IGNORECASE,
)

REGEX_STACK = re.compile(
    r"^(?P<sat>CBERS_4A_WFI|CBERS_4_AWFI|AMAZONIA_1_WFI)"
    r"_(?P<date>\d{8})_(?P<path>\d{3})_(?P<row>\d{3})_(?P<level>L\d)_STACK\.tif$",
    re.IGNORECASE,
)

REGEX_CENA_TIF = re.compile(
    r"^(?P<sat>.+?)_(?P<date>\d{8})_(?P<path>\d+)_(?P<row>\d+)_(?P<level>[^_]+)_STACK(?:_TOA)?\.tif$",
    re.IGNORECASE,
)

REGEX_XML = re.compile(
    r"^(?P<sat>.+?)_(?P<date>\d{8})_(?P<path>\d+)_(?P<row>\d+)_(?P<level>[^_]+).*\.xml$",
    re.IGNORECASE,
)