from pathlib import Path
from setuptools import find_packages, setup

# Lê o README.md como descrição longa, se existir na raiz do repositório
readme_path = Path(__file__).parent / "README.md"
long_description = readme_path.read_text(encoding="utf-8") if readme_path.exists() else ""

# Lê dependências do requirements.txt automaticamente, se existir
req_path = Path(__file__).parent / "requirements.txt"
if req_path.exists():
    install_requires = [
        line.strip()
        for line in req_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
else:
    install_requires = [
        # Caso não tenha requirements.txt, liste suas dependências aqui:
        # "numpy",
        # "rasterio",
    ]

setup(
    name="wfi-atmospheric-correction",
    version="0.1.0",
    author="AOlivr",
    description="Pipeline de correção atmosférica para imagens WFI",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/AOlivr/wfi-atmospheric-correction",
    packages=find_packages(),
    # Se você tiver apenas arquivos .py soltos na raiz (sem subpastas de pacote),
    # comente a linha 'packages=find_packages(),' acima e descomente a linha abaixo:
    # py_modules=["wfi_pipeline"],
    install_requires=install_requires,
    python_requires=">=3.9",
)
